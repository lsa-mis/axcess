import { Link, useLocation, useNavigate } from "react-router";
import {
  Info,
  LayoutDashboard,
  ListChecks,
  Menu,
  MessageSquarePlus,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Radar,
  Search,
  Settings,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "../lib/cn";
import { FEEDBACK_FORM_URL } from "../lib/scanCopy";
import { FRAMED, reportPaneLocation } from "../lib/framed";
import { Button, LinkButton, StatusMessage } from "./ui";
import BrandMark from "./BrandMark";
import CommandPalette from "./CommandPalette";
import ReportCrumb, { reportRouteMatch, useReportTrail, useTitleSubjectName } from "./ReportCrumb";
import { useBriefMessage } from "../hooks/useBriefMessage";
import { useScrollRestoration } from "../hooks/useScrollRestoration";
import { useSwipeNavigation } from "../hooks/useSwipeNavigation";
import { setPreference, usePreferences } from "../hooks/usePreferences";
import PreferenceEffects from "./PreferenceEffects";
import ShortcutsDialog from "./ShortcutsDialog";
import { OPENS_NEW_WINDOW } from "../lib/terms";

/**
 * One sidebar entry. ``isActive`` decides whether the item should render
 * as the highlighted current section, we compute it ourselves rather
 * than relying on ``NavLink``'s built-in matching because the routes
 * overlap (``/scans/new`` is a child of ``/scans``) and the default
 * matcher can't disambiguate "you're inside a scan" from "you're on
 * the new-scan form" cleanly.
 */
interface NavItem {
  to: string;
  label: string;
  icon: typeof LayoutDashboard;
  isActive: (pathname: string) => boolean;
}

/**
 * Nav lists DESTINATIONS only. "New scan" is an action, not a place: it is
 * the single global CTA at the top of the sidebar (the top bar on a phone,
 * where the sidebar is hidden), never in the nav. (Earlier versions had it
 * in several places plus per-page header buttons: three simultaneous
 * "New scan" affordances per screen.) Search and feedback are actions too:
 * they sit in the sidebar beside the nav, not inside it, so the landmark
 * still lists only places.
 */
const NAV: NavItem[] = [
  // The Dashboard is hidden for now; "/" redirects to Reports.
  {
    // ``Scans`` highlights for any /scans/* route INCLUDING the new-scan
    // form (it's contextually part of the scans section now that it has
    // no nav item of its own) and /findings/* (a finding always belongs
    // to a scan), the user never loses context for which section
    // they're in.
    to: "/scans",
    label: "Reports",
    icon: Radar,
    isActive: (p) =>
      p === "/scans" || p.startsWith("/scans/") || p.startsWith("/findings/"),
  },
  // The Product roadmap (/tracking) is hidden from the nav for now; the
  // route still resolves for anyone with the direct link.
];

/** Alt+1..3, in this order (Settings > Keyboard lists the same). */
const PLACE_SHORTCUTS: Record<string, string> = {
  Digit1: "/scans",
  Digit2: "/about",
  Digit3: "/settings",
};

/**
 * How long after a focus move a message is written, so that the two reach the
 * screen reader in that order. One frame later was not always enough: on a
 * page opened from Search, Orca took the focus move second and dropped the
 * message (heard 2026-12-08).
 */
const AFTER_FOCUS_MS = 250;

/** A single-character shortcut must never fire while someone is typing. */
function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
}

/**
 * App shell: UMich-Blue sidebar with Maize accent for the active item, the
 * single global "New scan" CTA, search and feedback; topbar with the
 * breadcrumb; skip-link for a11y, main content area.
 *
 * **As a panel of Compare reports** (`FRAMED`, lib/framed.ts) the shell draws
 * only the main content: no sidebar, no top bar, no skip link. Two panels sit
 * side by side, each about 460 px wide on a 1280 px screen, and a sidebar and
 * a top bar in each would repeat the outer page's own, twice, in the room the
 * report needs (W3C COGA, "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/: keep the page simple; no duplicate
 * controls for one function). The skip link goes with them: it skips blocks
 * repeated on every page (SC 2.4.1 Bypass Blocks, Level A), and without them
 * nothing comes before the main content. The `<main>` landmark stays, so a
 * screen reader user still lands on the page's content and its one `<h1>`.
 * The keyboard shortcuts are off in a panel too: they belong to the whole
 * window (search everything, the sidebar, the places), and inside a panel they
 * would act on that panel alone. Rejected: keeping the top bar for its trail,
 * as a way back; each panel has its own "Go back" on the outer page instead.
 */
export default function AppShell({ children }: { children: ReactNode }) {
  const { pathname, search, key } = useLocation();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const closeMobileNav = useCallback(() => setMobileNavOpen(false), []);
  const prefs = usePreferences();
  const sidebarCollapsed = prefs.sidebar === "collapsed";
  const shortcutsOn = prefs.shortcuts === "on";
  const navigate = useNavigate();
  const [commandOpen, setCommandOpen] = useState(false);
  const closeCommand = useCallback(() => setCommandOpen(false), []);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [sidebarNote, saySidebar] = useBriefMessage();
  const [pageNote, sayPage] = useBriefMessage();
  const pageNoteTimer = useRef<number | undefined>(undefined);
  const previousPath = useRef(pathname);
  const routeLabel = routeTitle(pathname);
  const reportMatch = reportRouteMatch(pathname);
  const subjectName = useTitleSubjectName(pathname);

  // Two-finger swipe back/forward in the desktop app, which has no browser
  // gesture of its own; a no-op in a browser tab, which does.
  useSwipeNavigation();

  // The rail's state is the Settings > Sidebar preference, so the toggle here
  // and the setting there are one value.
  const toggleSidebar = useCallback(
    () => setPreference("sidebar", sidebarCollapsed ? "open" : "collapsed"),
    [sidebarCollapsed],
  );

  // Cmd/Ctrl+K opens the search-everything palette anywhere in the app;
  // Cmd/Ctrl+B shows or hides the sidebar; Alt+1..3 go to the three places
  // and "?" lists them. All of it can be turned off in Settings, for readers
  // whose assistive tech wants the keys.
  useEffect(() => {
    if (!shortcutsOn || FRAMED) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && (event.key === "k" || event.key === "K")) {
        event.preventDefault();
        setCommandOpen((was) => !was);
        return;
      }
      if (
        (event.metaKey || event.ctrlKey) &&
        !event.altKey &&
        !event.shiftKey &&
        (event.key === "b" || event.key === "B")
      ) {
        // Below `md` the sidebar is not drawn at all (the top bar's menu
        // stands in for it), so the key would flip an invisible setting.
        if (!window.matchMedia("(min-width: 768px)").matches) return;
        event.preventDefault();
        toggleSidebar();
        // The button says its state through aria-expanded, but a shortcut
        // leaves focus where it was, so nothing else would tell a screen
        // reader user the key did anything.
        saySidebar(sidebarCollapsed ? "Sidebar shown" : "Sidebar hidden");
        return;
      }
      if (event.altKey && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
        // `code`, not `key`: on a Mac, Alt+1 types "¡".
        const to = PLACE_SHORTCUTS[event.code];
        if (to) {
          event.preventDefault();
          navigate(to);
        }
        return;
      }
      if (event.key === "?" && !event.metaKey && !event.ctrlKey && !isTyping(event.target)) {
        event.preventDefault();
        setShortcutsOpen(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [navigate, saySidebar, shortcutsOn, sidebarCollapsed, toggleSidebar]);

  // A page about one thing puts that thing first: "Images have no alt text
  // for screen readers, Issue evidence · Axcess", "permit-form.pdf, Document
  // · Axcess", "offer-2.png, Image · Axcess", "Gallery, Page details · Axcess".
  // Each was only the kind, alike for every issue type, document, image or
  // page, so two windows or two places in the history could not be told
  // apart (the developer's choices, 2026-12-09; useTitleSubjectName). SC
  // 2.4.2 Page Titled (Level A). Until the name has loaded, the page's kind
  // alone. "… page loaded" keeps the kind alone: the heading, read next,
  // names the thing.
  useEffect(() => {
    document.title = `${subjectName ? `${subjectName}, ` : ""}${routeLabel} · Axcess`;
  }, [subjectName, routeLabel]);

  useEffect(() => {
    setMobileNavOpen(false);
    if (previousPath.current !== pathname) {
      // `preventScroll` is the whole point: <main> starts below the topbar,
      // so a plain focus() scrolled it flush to the top of the viewport and
      // took the sidebar brand and the topbar with it. Every navigation
      // nudged the page down by the height of the chrome. Focus still moves
      // for screen-reader and keyboard users; the viewport just stays put.
      // In a panel, only while the panel has focus: its "Go back" button is
      // on the outer page, and a reader pressing it again and again must
      // keep focus there, not be pulled into the panel each time.
      // The page's name is said after focus has moved, never before. Focus on
      // <main> says only "main content", and a screen reader drops what it was
      // about to say when focus moves: with the message written first, Orca
      // never said which page had opened (Coverage: "main content", then the
      // page's own messages; heard 2026-12-08). Rejected: naming <main> after
      // the page, which would be heard again each time a reader came back into
      // it. SC 2.4.2 Page Titled (Level A) is the title's job; this is SC 4.1.3
      // Status Messages (Level AA). The first page needs none: the screen
      // reader reads the window title then.
      window.requestAnimationFrame(() => {
        if (FRAMED && !document.hasFocus()) return;
        document.getElementById("main")?.focus({ preventScroll: true });
        window.clearTimeout(pageNoteTimer.current);
        pageNoteTimer.current = window.setTimeout(
          () => sayPage(`${routeLabel} page loaded`),
          AFTER_FOCUS_MS,
        );
      });
      previousPath.current = pathname;
    }
  }, [pathname, routeLabel, sayPage]);

  // A new page starts at the top; Back and Forward return to where the
  // reader was (see the hook). Deliberately not inside the focus effect
  // above: that one runs in a requestAnimationFrame, which never fires while
  // the tab is in the background, and where the page starts should not
  // depend on whether anyone was watching it load.
  useScrollRestoration();

  // As a panel, tell Compare reports where this panel is after every change,
  // a filter or a search included (lib/framed.ts). Nothing outside a panel.
  useEffect(() => reportPaneLocation(routeLabel), [pathname, search, key, routeLabel]);

  // While Search is open, everything behind it cannot take focus, be clicked
  // or be read. Search is a native modal <dialog> (CommandPalette.tsx), and
  // the browser does that. It was a <div> that only said it was modal
  // (aria-modal), so the page behind could still take focus: a page whose
  // code loaded late, after Search was open again, moved focus to <main> or
  // to its own first field; Enter then did nothing, or submitted New scan's
  // form. `inert` on the page behind fixed that, but closing Search then left
  // focus on nothing (heard with Orca, 2026-12-08), and the native dialog does
  // both jobs. Checking for an open dialog before each focus move was
  // rejected: every page that sets focus would need the check. WAI-ARIA APG
  // Dialog (Modal) pattern,
  // https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/ (content outside
  // the dialog is inert; on closing, focus returns to what opened it); SC
  // 2.4.3 Focus Order, Level A.
  if (FRAMED) {
    // A panel: the page alone (see the comment on this component).
    return (
      <div className="ax-page min-h-screen">
        <StatusMessage as="div" className="sr-only">
          {pageNote}
        </StatusMessage>
        <main id="main" tabIndex={-1} className="min-w-0 px-4 py-5 sm:px-6">
          <div className="mx-auto min-w-0 max-w-[1440px]">{children}</div>
        </main>
        <PreferenceEffects />
      </div>
    );
  }
  return (
    <div className="ax-page min-h-screen">
      <a
        href="#main"
        className="sr-only-focusable fixed left-2 top-2 z-50 rounded-xs bg-umich-blue px-4 py-1.5 text-fg-inverse"
      >
        Skip to main content
      </a>

      <div className="flex min-h-screen items-start">
        <Sidebar
          collapsed={sidebarCollapsed}
          onToggle={toggleSidebar}
          toggleShortcut={shortcutsOn}
          onSearch={() => setCommandOpen(true)}
        />
        <div className="flex min-h-screen min-w-0 flex-1 flex-col">
          <TopBar
            mobileNavOpen={mobileNavOpen}
            onToggleMobileNav={() => setMobileNavOpen((open) => !open)}
            onCloseMobileNav={closeMobileNav}
          >
            {mobileNavOpen && <MobileNav pathname={pathname} onSearch={() => setCommandOpen(true)} />}
          </TopBar>
          <StatusMessage as="div" className="sr-only">
            {pageNote}
          </StatusMessage>
          <StatusMessage as="div" className="sr-only">
            {sidebarNote}
          </StatusMessage>
          <main
            id="main"
            tabIndex={-1}
            className="min-w-0 flex-1 overflow-auto px-4 py-6 sm:px-6 sm:py-8 lg:px-10"
          >
            <div className="mx-auto min-w-0 max-w-[1440px]">{children}</div>
          </main>
        </div>
      </div>

      <CommandPalette open={commandOpen} onClose={closeCommand} scanId={reportMatch?.scanId ?? null} />
      <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      <PreferenceEffects />
    </div>
  );
}

/**
 * The sidebar's two kinds of control look different on purpose, the way Zen's
 * sidebar sets its button tiles apart from its tab list. New scan and Search
 * are actions: two button tiles side by side at the top, in the app's own
 * button styles. The places below them are flat full-width rows, one of
 * which is lit as where you are.
 */
const SIDEBAR_TILE = "h-12 w-full px-2";

/** One sidebar row, shared by the nav links and the feedback link. */
const SIDEBAR_ROW =
  "group relative flex min-h-target w-full items-center gap-3 rounded-xs border border-transparent py-2.5 text-sm no-underline transition-[background-color,color,box-shadow] duration-150";
const SIDEBAR_ROW_IDLE = "font-medium text-fg-muted forced-colors:border-[Canvas] hover:bg-umich-blue/[0.07] hover:text-umich-blue";
/**
 * The current place is a white card, the way Zen marks its selected tab:
 * lighter than the sidebar, no outline. It was filled blue, which is the New
 * scan button's colour, so the place you were in read as another button. It
 * is a wide row with a bar on its left edge, which no button has, so shape as
 * well as colour tells the place from a button such as Search.
 *
 * Dark theme: the "white card" is the dark surface there, the same as the
 * sidebar, so the card vanished and its shadow could not show; and the blue
 * text (light blue in this theme) was dimmer than the idle rows' grey, so the
 * current place looked quieter than the rest. In dark it is a light-blue tint,
 * clearly lighter than the sidebar, with the brightest text (about 14:1 on
 * the sidebar, 9:1 on the tint) and the same bar. SC 1.4.11 Non-text
 * Contrast and SC 1.4.6 Contrast (Enhanced); the current place is also
 * aria-current="page", so it never rests on colour alone.
 */
const SIDEBAR_ROW_ACTIVE =
  "border-edge bg-surface font-semibold text-umich-blue shadow-nav-current before:absolute before:inset-y-2.5 before:left-0 before:w-1 before:rounded-r-full before:bg-umich-blue dark:bg-umich-blue/20 dark:text-fg dark:shadow-none";

/**
 * Search and feedback: reachable from every screen, so they live in the
 * shell. Search leads the sidebar, above the places it can take you;
 * feedback closes it, out of the way of the work. Collapsed, both keep
 * their full name on the control and in the tooltip.
 *
 * Feedback carries no scan context: Asana forms have no documented
 * URL-prefill contract, so there is no supported way to attach the current
 * page, and guessing at one could put a scanned URL into a third-party form.
 */
/**
 * The one "Create New Scan" action. Scan type is chosen on the new-scan page,
 * so this stays mode-neutral: the shell never makes users pick a workflow
 * before they have seen the explanation for each option.
 *
 * It looks and works the same on every screen, the New scan form included.
 * There it is marked aria-current="page", a link to where the reader already
 * is ("Start a new scan, current page, link"), and following it replaces the
 * history entry, so it adds no extra step to Back. It used to turn grey and
 * inert on the form (ghost, 50% opacity, aria-disabled, out of the tab
 * order): that read as broken or unavailable rather than "you are here", and
 * the shell's controls then differed from screen to screen. Changed at the
 * developer's request. Rests on SC 3.2.4 Consistent Identification (Level
 * AA): the same function is identified the same way wherever it appears;
 * and W3C COGA, "Making Content Usable" (https://www.w3.org/TR/coga-usable/):
 * the same control for the same job, everywhere.
 *
 * Its colours are the app's blue, not the `action` pair the other main buttons
 * take: navy with white in light (the same as theirs), light blue with dark
 * words in dark, where theirs is maize. The plus is the colour of the word. A
 * maize plus, and a maize button in dark, were tried in December 2026 and the
 * developer asked for the old colours back (2026-12-16). In dark it has the
 * fill of the chosen tab, 11:1 with its words (SC 1.4.6 Contrast
 * (Enhanced), Level AAA).
 */
const NEW_SCAN_COLOURS =
  "border-umich-blue bg-umich-blue text-fg-inverse hover:border-umich-blue-600 hover:bg-umich-blue-600";

function NewScanAction({
  iconOnly,
  className,
  labelClassName,
}: {
  iconOnly: boolean;
  className?: string;
  /** Classes for the "New scan" word, e.g. to show it only from a width up. */
  labelClassName?: string;
}) {
  const { pathname } = useLocation();
  const onNewScanForm = pathname === "/scans/new";
  return (
    <LinkButton
      to="/scans/new"
      variant="primary"
      size="md"
      className={cn(NEW_SCAN_COLOURS, className)}
      aria-current={onNewScanForm ? "page" : undefined}
      replace={onNewScanForm}
      aria-label="Start a new scan"
      title="Start a new accessibility scan"
    >
      {/* No colour of its own, so it always has the word's, in Windows High
          Contrast too, where a navy plus did not show on black. On the
          collapsed sidebar it is all there is to see (SC 1.4.11 Non-text
          Contrast, Level AA). */}
      <Plus className="h-5 w-5 shrink-0 [stroke-width:2.75]" aria-hidden />
      {/* "New scan" fits half the sidebar; the accessible name and tooltip
          keep the full phrase, which contains these words (SC 2.5.3). */}
      {!iconOnly && <span className={labelClassName}>New scan</span>}
    </LinkButton>
  );
}

function SearchAction({
  collapsed,
  onSearch,
  className,
}: {
  collapsed: boolean;
  onSearch: () => void;
  className?: string;
}) {
  return (
    <Button
      type="button"
      variant="secondary"
      onClick={onSearch}
      title="Search everything (Cmd/Ctrl+K)"
      className={cn(SIDEBAR_TILE, className)}
    >
      <Search className="h-5 w-5 shrink-0" aria-hidden />
      {/* The name is real text, the visible word and the rest in
          screen-reader-only text (WCAG technique C7), not an aria-label
          (repo rule: Interface language rule 8). Collapsed, all of it is
          screen-reader-only. The same words as the tooltip: the name gave
          only the Mac's key, "Cmd+K", on every system (heard with Orca on
          Linux, 2026-12-08). */}
      {collapsed ? (
        <span className="sr-only">Search everything (Cmd/Ctrl+K)</span>
      ) : (
        <span>
          Search<span className="sr-only"> everything (Cmd/Ctrl+K)</span>
        </span>
      )}
    </Button>
  );
}

function FeedbackAction({ collapsed }: { collapsed: boolean }) {
  return (
    <a
      href={FEEDBACK_FORM_URL}
      target="_blank"
      rel="noopener noreferrer"
      title={`Give feedback (${OPENS_NEW_WINDOW})`}
      className={cn(SIDEBAR_ROW, SIDEBAR_ROW_IDLE, collapsed ? "justify-center px-2" : "px-3")}
    >
      <MessageSquarePlus className="h-5 w-5 shrink-0" aria-hidden />
      {/* Real text, as Search's (see there). Where it opens comes from the
          shared phrase, as the title does: in the desktop app the name said
          "opens in a new tab" and the description "opens in your web
          browser" (heard with Orca in the desktop window, round 4,
          2026-12-09). Repo plain-language rule 5; SC 3.2.4 Consistent
          Identification (Level AA). */}
      {collapsed ? (
        <span className="sr-only">Give feedback ({OPENS_NEW_WINDOW})</span>
      ) : (
        <span>
          Give feedback<span className="sr-only"> ({OPENS_NEW_WINDOW})</span>
        </span>
      )}
    </a>
  );
}

/**
 * Coverage, About and Settings are places, but reference ones: they sit at the foot of
 * the sidebar with feedback rather than among the working sections, so the
 * nav above stays the places the work happens.
 *
 * Settings was considered right under Reports, where it would be found at
 * a glance. It stays here: moving it would mix the app's own utilities into
 * the places a reader works, and the foot group does not scroll away, so it
 * is always in view anyway. What WCAG asks is that the order never changes
 * from page to page (SC 3.2.3 Consistent Navigation, Level AA), which one
 * fixed foot group gives.
 */
const FOOT_PLACES = [
  // Coverage is a reference place too: what Axcess can check and what it has
  // found, not a place where a report is worked on. One entry serves both of
  // its parts (routes/Coverage.tsx); it is current on either of them.
  { to: "/coverage", label: "Coverage", name: "Coverage", icon: ListChecks },
  { to: "/about", label: "About", name: "About Axcess", icon: Info },
  { to: "/settings", label: "Settings", name: "Settings", icon: Settings },
] as const;

/**
 * How a place in the navigation is marked while you are in it: "page" on the
 * page the link opens, "true" on a page further in. On New scan, on a report
 * and on AI features, Orca said "Reports, current page" of a link that leads
 * to another page, next to the breadcrumb's own "current page" (heard
 * 2026-12-08). ARIA keeps "page" for "the current page within a set of
 * pages" and "true" for the current item in general
 * (https://www.w3.org/TR/wai-aria-1.2/#aria-current). It looks the same. SC
 * 1.3.1 Info and Relationships (Level A).
 */
function currentMark(active: boolean, pathname: string, to: string): "page" | "true" | undefined {
  if (!active) return undefined;
  return pathname.replace(/\/$/, "") === to ? "page" : "true";
}

function FootLink({
  place,
  collapsed,
  active,
}: {
  place: (typeof FOOT_PLACES)[number];
  collapsed: boolean;
  active: boolean;
}) {
  const Icon = place.icon;
  const { pathname } = useLocation();
  return (
    <Link
      to={place.to}
      aria-current={currentMark(active, pathname, place.to)}
      aria-label={collapsed ? place.name : undefined}
      title={collapsed ? place.name : undefined}
      className={cn(
        SIDEBAR_ROW,
        collapsed ? "justify-center px-2" : "px-3",
        active ? SIDEBAR_ROW_ACTIVE : SIDEBAR_ROW_IDLE,
      )}
    >
      <Icon className="h-5 w-5 shrink-0" aria-hidden />
      {!collapsed && <span>{place.label}</span>}
    </Link>
  );
}

/** One of the places in NAV, as a sidebar row; the narrow-screen menu uses the same row. */
function NavRow({ item, collapsed, active }: { item: NavItem; collapsed: boolean; active: boolean }) {
  const Icon = item.icon;
  const { pathname } = useLocation();
  return (
    <Link
      to={item.to}
      aria-current={currentMark(active, pathname, item.to)}
      title={collapsed ? item.label : undefined}
      aria-label={collapsed ? item.label : undefined}
      // min-h-target keeps every nav row at 44px for SC 2.5.5,
      // and the slightly larger icon (h-5) plus base text reads
      // as a primary surface, not a sub-list of links.
      className={cn(
        SIDEBAR_ROW,
        collapsed ? "justify-center px-2" : "px-3",
        active ? SIDEBAR_ROW_ACTIVE : SIDEBAR_ROW_IDLE,
      )}
    >
      <Icon className="h-5 w-5 shrink-0" aria-hidden />
      {!collapsed && <span>{item.label}</span>}
    </Link>
  );
}

/**
 * The sidebar and the top bar stand over the page: a lighter fill (`ax-bar`)
 * and a wide, faint shadow, with no line. The sidebar is the higher of the
 * two (z-[21] over the bar's z-20), so its shadow falls on the top bar as well
 * as on the page, and each of the three reads as its own layer.
 *
 * They were a grey ramp and a white bar, each with an outline. The redesign of
 * December 2026 first gave them the page's own colour and nothing else, so
 * that only the cards stood up; the developer asked for the separation back,
 * from shadow and not from lines (2026-12-16). It also groups what stays the
 * same on every screen apart from what changes (W3C COGA, "Making Content
 * Usable", https://www.w3.org/TR/coga-usable/, paraphrased), and it keeps the
 * top bar's edge clear when cards scroll under it. A shadow is not something
 * a reader needs in order to find the navigation: it is a landmark, in the
 * same place, and `border-edge-clear` draws its edge as a line in the contrast
 * settings and Windows High Contrast, which drops shadows. The narrow-screen
 * menu wears the same fill.
 */
const SHELL_FILL = "ax-bar";

function Sidebar({
  collapsed,
  onToggle,
  toggleShortcut,
  onSearch,
}: {
  collapsed: boolean;
  onToggle: () => void;
  /** Whether Cmd/Ctrl+B toggles it (keyboard shortcuts are on). */
  toggleShortcut: boolean;
  onSearch: () => void;
}) {
  const { pathname } = useLocation();
  const toggleWords =
    (collapsed ? "Expand sidebar" : "Collapse sidebar") + (toggleShortcut ? " (Cmd/Ctrl+B)" : "");
  return (
    <aside
      className={cn(
        // `fg` and `fg-muted` are above 7:1 on the page's colours and on the
        // card's, and this fill lies between them (`ax-bar`, styles.css), in
        // every theme (audits/contrast_helper.py checks each pair).
        "sticky top-0 z-[21] hidden h-screen shrink-0 flex-col overflow-y-auto border-r border-edge-clear text-fg shadow-sidebar transition-[width] duration-150 md:flex",
        SHELL_FILL,
        collapsed ? "w-16" : "w-64",
      )}
      aria-label="Primary"
    >
      <div
        className={cn(
          "flex h-[72px] shrink-0 items-center",
          collapsed ? "justify-center px-2" : "gap-1.5 px-5",
        )}
      >
        {/* Collapsed, the rail is 64px: a 44px target and the wordmark cannot
            both sit here, and the toggle has to win because it is the only way
            back. Expanded, the brand leads and the toggle sits at the far end. */}
        {!collapsed && (
          <>
            <BrandMark className="h-8 w-8 text-umich-blue" />
            {/* The logo: "axcess" in lowercase Comfortaa Bold (font-brand),
                the developer's choice. Comfortaa's round, one-storey "a"
                matches the mark's inner "a", so mark and word read as one
                logo. It is the only lowercase "axcess" and the only
                Comfortaa in the app: page titles, About and every sentence
                keep "Axcess", a name with its capital
                (docs/plain-language.md rule 11), in Atkinson Hyperlegible,
                because round letters look alike when small. Real text, not a
                picture of it: a screen reader says it the same either way,
                and it keeps the theme's colour. No negative letter spacing:
                that was tuned for Atkinson, and Comfortaa's own spacing is
                drawn for it. */}
            <span className="min-w-0 flex-1 truncate font-brand text-xl font-bold leading-tight">
              axcess
            </span>
          </>
        )}
        {/* eslint-disable-next-line react/forbid-elements -- Keep: the sidebar's own icon control, styled with the shell */}
        <button
          type="button"
          aria-expanded={!collapsed}
          title={toggleWords}
          onClick={onToggle}
          className="inline-flex min-h-target min-w-target shrink-0 items-center justify-center rounded-xs text-fg-muted transition-colors hover:bg-umich-blue/10 hover:text-umich-blue"
        >
          {collapsed ? (
            <PanelLeftOpen className="h-5 w-5" aria-hidden />
          ) : (
            <PanelLeftClose className="h-5 w-5" aria-hidden />
          )}
          {/* The same words as the tooltip, as Search's (see there), and no
              aria-keyshortcuts beside them: a different tooltip is read after
              the name, so Orca said the job twice and the keys twice (heard
              2026-12-08; the developer agreed to one set of words). */}
          <span className="sr-only">{toggleWords}</span>
        </button>
      </div>
      {/* Actions first, as one row of button tiles: New scan (filled, the
          primary action) beside Search. Collapsed, the rail is too narrow for
          two, so they stack as icon-only tiles. */}
      <div
        className={cn(
          "grid gap-2 pt-2",
          collapsed ? "grid-cols-1 px-2" : "grid-cols-2 px-3",
        )}
      >
        <NewScanAction iconOnly={collapsed} className={SIDEBAR_TILE} />
        <SearchAction collapsed={collapsed} onSearch={onSearch} />
      </div>
      <nav className={cn("flex-1 pb-5 pt-4", collapsed ? "px-2" : "px-3")}>
        <ul className="space-y-1">
          {NAV.map((item) => (
            <li key={item.to}>
              <NavRow item={item} collapsed={collapsed} active={item.isActive(pathname)} />
            </li>
          ))}
        </ul>
      </nav>
      <div className={cn("space-y-1 border-t border-edge-clear py-3", collapsed ? "px-2" : "px-3")}>
        <FeedbackAction collapsed={collapsed} />
        {FOOT_PLACES.map((place) => (
          <FootLink key={place.to} place={place} collapsed={collapsed} active={pathname === place.to || pathname.startsWith(`${place.to}/`)} />
        ))}
      </div>
    </aside>
  );
}

/**
 * A pure action bar. It used to also print "Accessibility audit /
 * <route name>", which restated the <h1> sitting a few pixels below it,
 * two orientation lines saying the same thing, neither of which said
 * *which report* you were in. The breadcrumb above each page title is now
 * the single answer to "where am I", and on a desktop that is all this bar
 * carries: "Create New Scan", search and feedback live in the sidebar. On a
 * phone the sidebar is hidden, so the bar keeps the brand, the menu button
 * and the new-scan action.
 */
function TopBar({
  mobileNavOpen,
  onToggleMobileNav,
  onCloseMobileNav,
  children,
}: {
  mobileNavOpen: boolean;
  onToggleMobileNav: () => void;
  onCloseMobileNav: () => void;
  /** The narrow-screen menu, while it is open (see `MobileNav`). */
  children?: ReactNode;
}) {
  const { match: inReport } = useReportTrail();
  const headerRef = useRef<HTMLElement | null>(null);
  const menuButtonRef = useRef<HTMLButtonElement | null>(null);

  // The open menu lies over the page (see `MobileNav`), so it closes the way
  // an overlay does: Escape, which puts focus back on the menu button; a
  // click or tap outside the bar and the menu; and focus leaving them, so
  // Tab past the last row cannot land on a link the menu is covering (SC
  // 2.4.11 Focus Not Obscured (Minimum), Level AA). The WAI-ARIA APG
  // Disclosure (Show/Hide) pattern, which the button follows
  // (https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/), asks only for
  // Enter and Space; these are what an overlay adds. Rejected: making the
  // page behind it inert, as for Search. The menu is not a dialog, it is the
  // page's own navigation shown in another place, and a reader may still
  // scroll the page to compare before choosing.
  useEffect(() => {
    if (!mobileNavOpen) return;
    const header = headerRef.current;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      onCloseMobileNav();
      menuButtonRef.current?.focus();
    };
    const onPointerDown = (event: PointerEvent) => {
      if (header && !header.contains(event.target as Node)) onCloseMobileNav();
    };
    const onFocusOut = (event: FocusEvent) => {
      const next = event.relatedTarget as Node | null;
      if (next && header && !header.contains(next)) onCloseMobileNav();
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    header?.addEventListener("focusout", onFocusOut);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
      header?.removeEventListener("focusout", onFocusOut);
    };
  }, [mobileNavOpen, onCloseMobileNav]);

  return (
    <header
      ref={headerRef}
      className={cn(
        "sticky top-0 z-20 flex h-[72px] items-center gap-2 border-b border-edge-clear px-4 shadow-topbar sm:gap-4 sm:px-6 lg:px-8",
        // The bar ends at the window's right edge, so its part of the light does.
        "bg-right-top",
        SHELL_FILL,
      )}
      role="banner"
    >
      {/* Below md, one line: the menu button, then where you are, then New
          scan. Inside a report "where you are" is the trail, as on a
          desktop, where the trail is in this bar too; elsewhere it is the
          logo, which the hidden sidebar carries on a desktop. The trail
          used to be a second sticky bar under this one, 53 px more of a
          phone's height held over the page on every report screen, and on
          other screens an empty 9 px strip; one bar keeps the page's room
          for the page (W3C COGA, "Making Content Usable",
          https://www.w3.org/TR/coga-usable/: keep the layout simple and the
          same; SC 1.4.10 Reflow, Level AA, asks that content not need two
          scroll directions at 320 px, and a tall sticky header eats the
          one direction left). Rejected: the logo and the trail together,
          which left the trail too little width at 320 px to name the
          report. The trail fits itself to the room it has (ReportCrumb
          cuts the longest crumb first). The trail is the same component
          as the desktop's, so it reads the same. */}
      <div className="flex min-w-0 flex-1 items-center gap-1.5 text-xl text-fg-muted md:hidden">
        {/* eslint-disable-next-line react/forbid-elements -- Keep: the top bar's menu control, styled with the shell */}
        <button
          ref={menuButtonRef}
          type="button"
          aria-label={
            mobileNavOpen
              ? "Close menu"
              : "Open menu"
          }
          aria-expanded={mobileNavOpen}
          aria-controls="mobile-primary-nav"
          onClick={onToggleMobileNav}
          className="inline-flex min-h-target min-w-target items-center justify-center rounded-xs text-fg hover:bg-surface-muted"
        >
          {mobileNavOpen ? (
            <X className="h-5 w-5" aria-hidden />
          ) : (
            <Menu className="h-5 w-5" aria-hidden />
          )}
        </button>
        {inReport ? (
          <div className="min-w-0 flex-1">
            {/* Below 640 px only the step up fits (ReportCrumb says why). */}
            <div className="sm:hidden">
              <ReportCrumb compact />
            </div>
            <div className="hidden sm:block">
              <ReportCrumb />
            </div>
          </div>
        ) : (
          // The same logo as the sidebar's (see there). One line tall, and it
          // wraps: when a reader's wider text spacing leaves no room for the
          // word at 320px, the word drops out of sight whole and the mark
          // stays, as on the collapsed sidebar. It ran on under New scan, which
          // hid its last letters (SC 1.4.12 Text Spacing, Level AA). Rejected:
          // New scan without its word, when a word says more than a plus.
          <span className="flex h-8 min-w-0 flex-wrap items-center gap-x-1.5 overflow-hidden">
            <BrandMark className="h-8 w-8 text-xs" />
            <span className="font-brand font-bold leading-8 text-fg">axcess</span>
          </span>
        )}
      </div>
      {/* flex-1: the trail's room is the bar's, not its own content's. The
          crumbs are cut to fit this width, so a width that followed them
          would shrink with every cut. */}
      <div className="hidden min-w-0 flex-1 md:block">
        <ReportCrumb />
      </div>
      {/* The same New scan button as the sidebar's, word and all, from
          360 px up: a plus sign alone says less than the button everywhere
          else, and words are what people know (W3C COGA, "Making Content
          Usable", https://www.w3.org/TR/coga-usable/; repo rule: Interface
          language rule 8). Below 360 px the word is hidden from sight only
          (sr-only, WCAG technique C7) and the "+" stays: at 320 px the word
          covered the end of the "axcess" logo and cut the back link to
          "Report #" (round 4; round 3, question 3). The developer chose this
          on 2026-12-10; it gives the logo and the trail about 90 px.
          Rejected: moving New scan into the side menu at that width, one
          more step to the app's main action. The accessible name, "Start a
          new scan", is unchanged and still holds the visible words where
          they show (SC 2.5.3 Label in Name, Level A); the button stays 44 px
          high and 52 px wide (SC 2.5.5 Target Size (Enhanced), Level AAA).
          SC 1.4.10 Reflow (Level AA). */}
      <div className="ml-auto flex shrink-0 items-center gap-2 md:hidden">
        <NewScanAction iconOnly={false} className="gap-1.5 px-3.5" labelClassName="max-[359px]:sr-only" />
      </div>
      {children}
    </header>
  );
}

/**
 * The sidebar's stand-in below md, built from the sidebar's own parts in the
 * sidebar's order and look: Search, then the places (Reports), then, after a
 * line, Give feedback, About and Settings. One column, each row the full
 * width and 44 px tall, the label after its icon at the left edge, the
 * current place the same white card with a bar as in the sidebar.
 *
 * It was a navy panel of its own: Reports alone in a three-column grid,
 * then Search, About, Settings and Give feedback in a two-column grid with
 * centred labels. The same navigation looked different on a phone and on a
 * desktop, in a different order (SC 3.2.3 Consistent Navigation and SC
 * 3.2.4 Consistent Identification, both Level AA; W3C COGA, "Making Content
 * Usable", https://www.w3.org/TR/coga-usable/: the same control for the
 * same job, everywhere), centred labels in a grid were harder to scan than
 * a list down one edge, and Search and Give feedback took their names from
 * an aria-label. Built from the same parts (SearchAction, NavRow,
 * FeedbackAction, FootLink), the two cannot drift apart again. New scan is
 * not repeated here: it is the New scan button in the top bar, always in
 * view.
 *
 * It lies over the page, inside the sticky top bar and just under it, not
 * in the page's flow. In the flow it opened at the very top of the page, so
 * after scrolling down, the menu button in the sticky bar seemed to do
 * nothing until the reader scrolled back up (found on hardware by the
 * developer). Under the bar it opens where the reader is, and it scrolls
 * inside itself when it is taller than the screen, so its last row is always
 * reachable (SC 1.4.10 Reflow, Level AA). How it closes is with the bar
 * (`TopBar`).
 */
function MobileNav({ pathname, onSearch }: { pathname: string; onSearch: () => void }) {
  return (
    <div
      id="mobile-primary-nav"
      className={cn(
        "absolute inset-x-0 top-full max-h-[calc(100dvh-72px)] overflow-y-auto overscroll-contain",
        // It continues the top bar, in the same fill, so its foot needs a line
        // and a shadow to show where it ends. The clip cuts that shadow (and the
        // light it has along its top in the dark theme) off above the menu,
        // where it drew a line between the menu and the bar.
        "border-b border-border px-3 pb-4 pt-1 text-fg shadow-raised [clip-path:inset(1px_-8rem_-10rem)] md:hidden",
        // It starts 72px down the window, so its part of the light does too.
        "bg-[position:0_-72px]",
        SHELL_FILL,
      )}
    >
      {/* Full width here, so its icon and word start where the rows' do,
          not centred: one edge to read down (the sidebar centres them in
          its half-width tile). */}
      <SearchAction collapsed={false} onSearch={onSearch} className="justify-start gap-3 px-3" />
      <nav aria-label="Primary" className="pt-3">
        <ul className="space-y-1">
          {NAV.map((item) => (
            <li key={item.to}>
              <NavRow item={item} collapsed={false} active={item.isActive(pathname)} />
            </li>
          ))}
        </ul>
      </nav>
      <div className="mt-3 space-y-1 border-t border-border pt-3">
        <FeedbackAction collapsed={false} />
        {FOOT_PLACES.map((place) => (
          <FootLink key={place.to} place={place} collapsed={false} active={pathname === place.to || pathname.startsWith(`${place.to}/`)} />
        ))}
      </div>
    </div>
  );
}

function routeTitle(pathname: string): string {
  const routes: Array<[RegExp, string]> = [
    [/^\/$/, "Reports"],
    [/^\/scans\/?$/, "Reports"],
    [/^\/scans\/new\/?$/, "New scan"],
    [/^\/scans\/protected\/new\/?$/, "New scan"],
    [/^\/scans\/\d+\/protected\/manual-checks\/?$/, "Manual checks for the sign-in scan"],
    [/^\/scans\/\d+\/protected\/issues\/?$/, "Sign-in scan issues"],
    [/^\/scans\/\d+\/protected\/?$/, "Sign-in scan"],
    [
      /^\/scans\/\d+\/(?:review|manual-checks|handoff)\/?$/,
      "Accessibility issues",
    ],
    [/^\/scans\/\d+\/pages\/\d+\/inspect\/?$/, "Page inspector"],
    [/^\/scans\/\d+\/pages\/\d+\/?$/, "Page details"],
    [/^\/scans\/\d+\/pages\/?$/, "Pages visited"],
    [/^\/scans\/\d+\/issues\/[^/]+\/pages\/\d+\/screenshots\/?$/, "Issue screenshots"],
    [/^\/scans\/\d+\/issues\/[^/]+\/pages\/?$/, "Pages with this issue type"],
    [/^\/scans\/\d+\/issues\/[^/]+\/?$/, "Issue evidence"],
    [/^\/scans\/\d+\/issues\/?$/, "Accessibility issues"],
    // One image of the Images tab: the trail's word (ReportCrumb). It had
    // no line here, so its window was "Page not found · Axcess" and Orca
    // said "Page not found page loaded" (heard 2026-12-09). SC 2.4.2 Page
    // Titled (Level A).
    [/^\/scans\/\d+\/images\/\d+\/?$/, "Image"],
    [/^\/scans\/\d+\/images\/?$/, "Images and alt text"],
    [/^\/scans\/\d+\/findings\/grouped\/?$/, "Images, grouped by issue type"],
    [/^\/scans\/\d+\/findings\/?$/, "Images"],
    [/^\/scans\/\d+\/a11y\/by-rule\/?$/, "Rule check issues by rule"],
    [/^\/scans\/\d+\/a11y\/?$/, "Rule check issues by WCAG criterion"],
    [/^\/scans\/\d+\/compare\/?$/, "Compare reports"],
    [/^\/scans\/\d+\/compare\/changes\/?$/, "What changed"],
    [/^\/scans\/\d+\/documents\/?$/, "Documents"],
    [/^\/scans\/\d+\/documents\/\d+\/?$/, "Document"],
    // Only running scans and scans that saved no page render here; a scan
    // with saved pages redirects to its issue table, however it ended.
    [/^\/scans\/\d+\/?$/, "Scan status"],
    [/^\/findings\/\d+\/?$/, "Image details"],
    [/^\/tracking\/?$/, "Product roadmap"],
    [/^\/coverage\/?$/, "What Axcess checks"],
    [/^\/coverage\/found\/?$/, "What Axcess found"],
    [/^\/about\/?$/, "About"],
    [/^\/settings\/?$/, "Settings"],
    [/^\/settings\/ai\/?$/, "AI features"],
    // Match the welcome heading so route announcements use the same words
    // (WCAG 2.2 SC 3.2.4 Consistent Identification, Level AA).
    [/^\/welcome\/ai\/?$/, "Choose whether to use AI features"],
  ];
  for (const [pattern, title] of routes) {
    if (pattern.test(pathname)) return title;
  }
  return "Page not found";
}
