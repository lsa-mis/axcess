import type { LocalLoginScanPayload, NewScanPayload, ScanSettingsSnapshot } from "../../api/types";
import scanDefaults from "../../../../../rules/scan_defaults.json";
import { withScheme } from "../../lib/webAddress";
import { ERRORS, NUMBERS, SUBMIT, URL_COPY } from "./copy";
import {
  CUSTOM_USER_AGENT_CHOICE,
  DEFAULT_USER_AGENT_CHOICE,
  knownChoice,
  MAX_USER_AGENT_LENGTH,
  userAgentToSend,
} from "./userAgents";

/**
 * One settings model for both scan forms.
 *
 * The public and login forms used to keep two hand-written state objects
 * with different keys, different defaults, and three checkboxes the login
 * form rendered permanently disabled "for parity". `NewScanPayload` is the
 * superset, so it is the model; a `ScanPolicy` says how one mode narrows it:
 * caps, values that cannot change, and which words the URL field uses. The
 * form renders the same components under either policy and the login
 * payload is derived at submit time.
 */
export type ScanSettings = NewScanPayload;
export type ScanMode = "public" | "login";

/** "form" is a problem with no single field behind it: the server said no. */
export type FieldKey =
  | "url"
  | "start_at"
  | "max_pages"
  | "max_depth"
  | "max_documents"
  | "user_agent"
  | "authorized"
  | "image_ack"
  | "form";
export type FieldError = { field: FieldKey; message: string };

export type ScanPolicy = {
  mode: ScanMode;
  caps: { max_pages: number; max_depth: number; max_documents: number; rps: number; workers: number };
  /** The scan that runs when nothing is touched; what the default card lists. */
  defaults: ScanSettings;
  /** Settings this mode pins; the form neither shows nor sends a control for them. */
  fixed: Partial<ScanSettings>;
  fixedNote: string | null;
  urlLabel: string;
  urlHelp: string;
  urlPlaceholder: string;
  submitLabel: string;
  submitPendingLabel: string;
  submitNote: string;
  /** A message for the URL field, or null when the address is usable. */
  validateUrl: (raw: string) => string | null;
};

/** Every setting the default card and `isDefault` compare; never the URL. */
const SETTING_KEYS = [
  "max_pages",
  "all_pages",
  "max_depth",
  "rps",
  "workers",
  "include_subdomain",
  "whole_host",
  "ignore_robots",
  "skip_ocr",
  "skip_vlm",
  "static_only",
  "show_browser",
  "minimize_browser",
  "scan_engine",
  "skip_interaction",
  "let_buttons_send",
  "skip_keyboard",
  "skip_responsive",
  "skip_semantic",
  "skip_focus",
  "skip_markup",
  "skip_documents",
  "google_sign_in",
  "max_documents",
  "all_documents",
  "skip_visual",
  "skip_forms",
  "send_empty_forms",
  "skip_rendered_storage",
  "axe_level",
  "wcag_version",
  // The choice, not the typed text: text left in the box after choosing
  // another entry is not sent, so it does not make the settings Customized.
  "user_agent_choice",
] as const satisfies ReadonlyArray<keyof ScanSettings>;

/**
 * The scan that runs when nothing is touched. The server owns these values
 * (`audit/rules/scan_defaults.json`; the reasons are beside
 * `SCAN_DEFAULTS` in `src/audit/scan_defaults.py`) and this form reads
 * the same file, so a scan started here, with `axcess scan start` or through
 * the API is the same scan. Until 2026-12-07 the form kept its own copy, and
 * four checks differed. Read when the app is built, not from a request, so
 * New scan never waits for its own defaults.
 */
export const PUBLIC_DEFAULTS: ScanSettings = {
  ...(scanDefaults.public as Omit<ScanSettings, "url" | "start_at" | "user_agent" | "search">),
  url: "",
  start_at: "",
  user_agent: "",
};

/**
 * The login form's own defaults: the public ones, and only what differs.
 * From the same file, which the server reads too (`SIGN_IN_DEFAULTS` in
 * `src/audit/scan_defaults.py`, with the reason for each).
 */
export const LOGIN_DEFAULTS: ScanSettings = { ...PUBLIC_DEFAULTS, ...scanDefaults.sign_in };

// The site name part of an address: after any scheme, up to the first "/"
// or "#". A "?" stays in, since a pattern may use it (bus?.umich.edu).
function siteName(raw: string): string {
  return raw.trim().replace(/^[a-z][a-z0-9+.-]*:\/\//i, "").split(/[/#]/, 1)[0] ?? "";
}

/**
 * True when the address may name several sites with wildcards
 * (*.bus.umich.edu, bus*.umich.edu, bus?.umich.edu, bus[12].umich.edu).
 *
 * Only "may": the server decides what is a pattern and whether it can be
 * scanned (`url_policy.parse_address_pattern`), and the scope line under the
 * field says its answer while the person types. The browser cannot read a
 * pattern as an address (it takes "?" as the start of a query), so for one
 * the form leaves its own address checks to the server rather than keep a
 * second copy of the rules here (AGENTS.md, "Remove or reuse code").
 */
export function mayBePattern(raw: string): boolean {
  const site = siteName(raw);
  const ipv6 = site.startsWith("[") && site.slice(0, site.indexOf("]") + 1).includes(":");
  return !ipv6 && /[*?[]/.test(site);
}

/** True when the address starts with "*.", which means "and its subdomains". */
export function startsWithAnySubdomain(raw: string): boolean {
  return siteName(raw).startsWith("*.");
}

/**
 * The address and "Follow links to subdomains" kept in step (the developer's
 * decision, 2026-12-10). An address that starts with "*." turns the switch
 * on; turning the switch off takes the "*." away, so the address and the
 * switch never say two different things. Turning the switch on leaves the
 * address alone: a plain address with the switch on is the same scan, and
 * adding "*." to "www.bus.umich.edu" would change which site it starts at.
 *
 * This is two controls for one setting, which the repo's rule on one
 * control per job warns about (W3C COGA, "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/: one way to do one thing). The
 * developer chose it so that a typed pattern works as people expect from
 * file names; keeping the two in step is what stops them from disagreeing
 * (WCAG 2.2 SC 3.2.4 Consistent Identification, Level AA).
 *
 * Start at is cleared when the address can no longer be a pattern, so a
 * hidden value is never sent.
 */
export function withAddressRules(previous: ScanSettings, patch: Partial<ScanSettings>): ScanSettings {
  const next = { ...previous, ...patch };
  if (patch.url !== undefined) {
    if (startsWithAnySubdomain(patch.url)) next.include_subdomain = true;
    if (!mayBePattern(patch.url)) next.start_at = "";
  }
  if (patch.include_subdomain === false && startsWithAnySubdomain(next.url)) {
    next.url = next.url.replace(/^(\s*(?:[a-z][a-z0-9+.-]*:\/\/)?)\*\./i, "$1");
  }
  return next;
}

// The address as it will be scanned: a scheme typed or not, it is completed
// first (lib/webAddress.ts), so validation, the summary and the payloads all
// see the same address.
function parseUrl(raw: string): URL | null {
  try {
    return new URL(withScheme(raw));
  } catch {
    return null;
  }
}

export const PUBLIC_POLICY: ScanPolicy = {
  mode: "public",
  // 20,000 pages at most (2026-11-16, the developer's decision; it was
  // 10,000). Mirrors PUBLIC_MAX_PAGES in src/audit/web/scan_settings.py.
  // Maximum documents to download: 20,000 in both modes, as the page
  // limit's public cap. Mirrors MAX_DOCUMENTS in scan_settings.py.
  caps: { max_pages: 20000, max_depth: 20, max_documents: 20000, rps: 50, workers: 32 },
  defaults: PUBLIC_DEFAULTS,
  fixed: {},
  fixedNote: null,
  urlLabel: URL_COPY.public.label,
  urlHelp: URL_COPY.public.help,
  urlPlaceholder: URL_COPY.public.placeholder,
  submitLabel: SUBMIT.public.label,
  submitPendingLabel: SUBMIT.public.pending,
  submitNote: SUBMIT.public.note,
  validateUrl: (raw) => {
    if (!raw.trim()) return ERRORS.urlEmpty;
    // The server checks a pattern; see mayBePattern.
    if (mayBePattern(raw)) return null;
    const url = parseUrl(raw);
    if (!url || (url.protocol !== "http:" && url.protocol !== "https:")) {
      return ERRORS.urlNotHttp;
    }
    return null;
  },
};

export const LOGIN_POLICY: ScanPolicy = {
  mode: "login",
  // 10,000 pages at most (2026-11-16; it was 2,500): the developer raised
  // the sign-in default to 10,000, so the cap rose with it. Kept at 10,000,
  // under the public 20,000: it mirrors LocalLoginScanRequest in
  // src/audit/web/server.py and the sign-in index's own 10,000-page limit
  // (src/audit/protected/companion.py, repository.py).
  caps: { max_pages: 10000, max_depth: 20, max_documents: 20000, rps: 5, workers: 8 },
  defaults: LOGIN_DEFAULTS,
  // Nothing is fixed (2026-11-16, the developer's decision): the sign-in
  // form offers every setting the public form does, 1:1, and
  // tests/ui/test_new_scan_form.py checks that no setting is missing. Until
  // then it held back the page limit's "no limit", subdomains, robots.txt,
  // the fast scan, the focus, page code, AI review, visual and form error
  // checks, and the browser name. Where a setting means something more
  // behind a sign-in, its hint says so (SIGN_IN_NOTES in copy.ts). Defaults
  // may still differ (LOGIN_DEFAULTS).
  // The document check too, since 2026-11-16 (the developer's decision):
  // in a sign-in scan its files download through the signed-in browser,
  // also from other sites (2026-11-30: the developer's decision to describe
  // what the code does; copy.ts, the switch's signed-in hint).
  fixed: {},
  fixedNote: null,
  urlLabel: URL_COPY.login.label,
  urlHelp: URL_COPY.login.help,
  urlPlaceholder: URL_COPY.login.placeholder,
  submitLabel: SUBMIT.login.label,
  submitPendingLabel: SUBMIT.login.pending,
  submitNote: SUBMIT.login.note,
  validateUrl: (raw) => {
    if (!raw.trim()) return ERRORS.urlEmpty;
    // The server checks a pattern; see mayBePattern.
    if (mayBePattern(raw)) return null;
    const url = parseUrl(raw);
    if (!url) return ERRORS.urlNotHttp;
    if (url.protocol !== "https:") return ERRORS.urlNotHttps;
    if (url.username || url.password || url.search || url.hash) {
      return ERRORS.urlHasExtras;
    }
    return null;
  },
};

export function policyFor(mode: ScanMode): ScanPolicy {
  return mode === "login" ? LOGIN_POLICY : PUBLIC_POLICY;
}

export function isFixed(policy: ScanPolicy, key: keyof ScanSettings): boolean {
  return key in policy.fixed;
}

/** Apply a mode's pinned values; used when settings are created or a mode changes. */
export function applyPolicy(settings: ScanSettings, policy: ScanPolicy): ScanSettings {
  return { ...settings, ...policy.fixed };
}

/** True when every non-URL setting still matches the mode's defaults. */
export function isDefault(settings: ScanSettings, policy: ScanPolicy): boolean {
  return SETTING_KEYS.every((key) => settings[key] === policy.defaults[key]);
}

/** The smallest value either limit accepts; the largest is the mode's cap. */
export const LIMIT_MIN = 1;

/** A limit as the cards print it; "?" while its box is empty. */
export function limitText(value: number): string {
  return Number.isFinite(value) ? value.toLocaleString() : "?";
}

/**
 * A message for one of the limits (Maximum pages, Maximum link depth,
 * Maximum documents to download), or null when the value is
 * usable. The number field hands over `NaN` for an empty box, so "empty"
 * is its own message rather than a silent 0 or a silent default. Nothing is
 * clamped: a value outside the range is named, with the range, so the
 * reader decides what they meant.
 */
export function limitError(
  key: "max_pages" | "max_depth" | "max_documents",
  value: number,
  policy: ScanPolicy,
): string | null {
  const { label } = NUMBERS[key];
  const max = policy.caps[key];
  if (!Number.isFinite(value)) return ERRORS.limitEmpty(label, LIMIT_MIN, max);
  if (!Number.isInteger(value)) return ERRORS.limitWhole(label);
  if (value < LIMIT_MIN) return ERRORS.limitMin(label, LIMIT_MIN);
  if (value > max) return ERRORS.limitMax(label, max, policy.mode);
  return null;
}

/** Everything the form validates before it lets a scan start. */
export function validateScan(
  settings: ScanSettings,
  policy: ScanPolicy,
  extras: { authorized?: boolean; imageAck?: boolean } = {},
): FieldError[] {
  const errors: FieldError[] = [];
  const urlMessage = policy.validateUrl(settings.url);
  if (urlMessage) errors.push({ field: "url", message: urlMessage });
  for (const key of ["max_pages", "max_depth"] as const) {
    // With no page limit the Maximum pages box is off, so its value is not checked.
    if (key === "max_pages" && settings.all_pages && !isFixed(policy, "all_pages")) continue;
    const message = limitError(key, settings[key], policy);
    if (message) errors.push({ field: key, message });
  }
  // Only while its box is on: the document check on, with a limit.
  if (!settings.skip_documents && !settings.all_documents) {
    const message = limitError("max_documents", settings.max_documents, policy);
    if (message) errors.push({ field: "max_documents", message });
  }
  if (settings.user_agent_choice === CUSTOM_USER_AGENT_CHOICE) {
    const message = userAgentError(settings.user_agent);
    if (message) errors.push({ field: "user_agent", message });
  }
  if (policy.mode === "login") {
    if (!extras.authorized) {
      errors.push({ field: "authorized", message: ERRORS.notAuthorized });
    }
    if (!settings.skip_ocr && !extras.imageAck) {
      errors.push({ field: "image_ack", message: ERRORS.imageAck });
    }
  }
  return errors;
}

/**
 * A message for a typed browser name (user agent), or null when it can be
 * sent. The same rules the server applies (`audit.crawler.user_agent`).
 */
export function userAgentError(typed: string): string | null {
  const text = typed.trim();
  if (!text) return ERRORS.userAgentEmpty;
  if (text.length > MAX_USER_AGENT_LENGTH) return ERRORS.userAgentLong(MAX_USER_AGENT_LENGTH);
  if (!/^[\x20-\x7e]+$/.test(text)) return ERRORS.userAgentCharacters;
  return null;
}

/**
 * What the public create endpoint is sent: the address completed, and the
 * chosen browser's exact string in `user_agent` (empty for Axcess's own
 * name, which the server fills in).
 */
export function publicPayload(settings: ScanSettings): ScanSettings {
  return {
    ...settings,
    url: withScheme(settings.url),
    user_agent: userAgentToSend(settings.user_agent_choice, settings.user_agent) ?? "",
  };
}

/** The subset the local-login API accepts, with the URL normalized. */
export function toLocalLoginPayload(
  settings: ScanSettings,
  extras: { imageAck: boolean },
): LocalLoginScanPayload {
  // A pattern goes as typed: the browser would read its "?" as a query.
  const seed = mayBePattern(settings.url) ? null : parseUrl(settings.url);
  return {
    search: settings.search ?? null,
    seed_url: seed ? seed.toString() : withScheme(settings.url),
    start_at: settings.start_at,
    approved_auth_origins: [],
    authorization_acknowledged: true,
    max_pages: settings.max_pages,
    all_pages: settings.all_pages,
    max_depth: settings.max_depth,
    rps: settings.rps,
    workers: settings.workers,
    whole_host: settings.whole_host,
    include_subdomain: settings.include_subdomain,
    ignore_robots: settings.ignore_robots,
    static_only: settings.static_only,
    show_browser: settings.show_browser,
    minimize_browser: settings.show_browser && settings.minimize_browser,
    scan_engine: settings.scan_engine,
    axe_level: settings.axe_level,
    wcag_version: settings.wcag_version,
    skip_interaction: settings.skip_interaction,
    // Only with Click-Through, as the empty forms choice below needs its check.
    let_buttons_send: !settings.skip_interaction && settings.let_buttons_send,
    skip_keyboard: settings.skip_keyboard,
    skip_responsive: settings.skip_responsive,
    skip_focus: settings.skip_focus,
    skip_markup: settings.skip_markup,
    skip_documents: settings.skip_documents,
    // Only with the document check, which alone uses it: its switch is
    // hidden while the check is off, so a hidden "on" is never sent (the
    // server refuses the pair).
    google_sign_in: !settings.skip_documents && settings.google_sign_in,
    max_documents: settings.max_documents,
    all_documents: settings.all_documents,
    skip_semantic: settings.skip_semantic,
    skip_visual: settings.skip_visual,
    skip_forms: settings.skip_forms,
    send_empty_forms: !settings.skip_forms && settings.send_empty_forms,
    user_agent_choice: settings.user_agent_choice,
    user_agent: userAgentToSend(settings.user_agent_choice, settings.user_agent) ?? "",
    skip_ocr: settings.skip_ocr,
    skip_vlm: settings.skip_vlm,
    skip_rendered_storage: settings.skip_rendered_storage,
    image_analysis_acknowledged: extras.imageAck,
  };
}

/**
 * The positive switches the groups render, and the payload field each one
 * writes. `on` reads the setting the way the label says it; `set` writes
 * the field the API expects, inverting the `skip_*` ones here and nowhere
 * else.
 */
export type SwitchKey =
  | "whole_host"
  | "include_subdomain"
  | "ignore_robots"
  | "click_through"
  | "let_buttons_send"
  | "keyboard"
  | "focus"
  | "markup"
  | "documents"
  | "google"
  | "forms"
  | "responsive"
  | "skip_rendered_storage"
  | "ocr"
  | "vision"
  | "semantic"
  | "motion"
  | "static_only";

const SWITCH_FIELDS: Record<SwitchKey, { field: keyof ScanSettings; inverted: boolean }> = {
  whole_host: { field: "whole_host", inverted: false },
  include_subdomain: { field: "include_subdomain", inverted: false },
  ignore_robots: { field: "ignore_robots", inverted: false },
  click_through: { field: "skip_interaction", inverted: true },
  let_buttons_send: { field: "let_buttons_send", inverted: false },
  keyboard: { field: "skip_keyboard", inverted: true },
  focus: { field: "skip_focus", inverted: true },
  markup: { field: "skip_markup", inverted: true },
  documents: { field: "skip_documents", inverted: true },
  google: { field: "google_sign_in", inverted: false },
  forms: { field: "skip_forms", inverted: true },
  responsive: { field: "skip_responsive", inverted: true },
  skip_rendered_storage: { field: "skip_rendered_storage", inverted: false },
  ocr: { field: "skip_ocr", inverted: true },
  vision: { field: "skip_vlm", inverted: true },
  semantic: { field: "skip_semantic", inverted: true },
  motion: { field: "skip_visual", inverted: true },
  static_only: { field: "static_only", inverted: false },
};

/**
 * Where the scanning browser is ("Scanning browser window", SpeedGroup):
 * one choice, sent as two fields the API already had or extends
 * compatibly. `show_browser` alone is "Shown"; with `minimize_browser`,
 * "Open but minimized"; neither is "Hidden" (headless).
 */
export type BrowserWindow = "hidden" | "shown" | "minimized";

export function browserWindow(settings: ScanSettings): BrowserWindow {
  if (!settings.show_browser) return "hidden";
  return settings.minimize_browser ? "minimized" : "shown";
}

export function browserWindowPatch(choice: BrowserWindow): Partial<ScanSettings> {
  return { show_browser: choice !== "hidden", minimize_browser: choice === "minimized" };
}

export function switchField(key: SwitchKey): keyof ScanSettings {
  return SWITCH_FIELDS[key].field;
}

export function switchOn(settings: ScanSettings, key: SwitchKey): boolean {
  const { field, inverted } = SWITCH_FIELDS[key];
  const value = Boolean(settings[field]);
  return inverted ? !value : value;
}

/** The patch that turns a switch on or off, plus the consequences the old
 *  handlers applied by hand (OCR off turns the vision model off, and so on). */
export function switchPatch(
  settings: ScanSettings,
  key: SwitchKey,
  on: boolean,
): Partial<ScanSettings> {
  const { field, inverted } = SWITCH_FIELDS[key];
  const patch: Partial<ScanSettings> = { [field]: inverted ? !on : on };
  if (key === "ocr" && !on) patch.skip_vlm = true;
  if (key === "static_only" && on) patch.skip_interaction = true;
  void settings;
  return patch;
}

/**
 * The checks a scan runs on each page, and whether each one will run.
 *
 * Every "N of M on" on the page is counted from this one list: the Checks
 * and Local AI headers each count their own group, and the summary rail
 * counts both, so the three numbers always add up. A check counts as on
 * only when it will actually run, so a switch that is still on but cannot
 * work (a browser check under Fast crawl) is off here, and a check this
 * mode does not offer is not counted at all. Click-Through, the scope
 * switches and storage are not checks: they change which pages and states
 * are covered, and the Coverage header describes them instead.
 */
export type CheckGroup = "checks" | "localAi";
export type CheckItem = { key: SwitchKey; group: CheckGroup; label: string; on: boolean };

const CHECKS: ReadonlyArray<{ key: SwitchKey; group: CheckGroup; label: string }> = [
  { key: "keyboard", group: "checks", label: "Keyboard traps" },
  { key: "focus", group: "checks", label: "Focus visibility" },
  { key: "markup", group: "checks", label: "Page code" },
  { key: "forms", group: "checks", label: "Form errors" },
  { key: "responsive", group: "checks", label: "Responsive & zoom" },
  // Last of the checks, as its switch is; it needs no browser (finding a
  // page's links works in Fast scan too).
  { key: "documents", group: "checks", label: "Documents" },
  { key: "ocr", group: "localAi", label: "Image text (OCR)" },
  { key: "vision", group: "localAi", label: "Vision model" },
  { key: "semantic", group: "localAi", label: "Wording review" },
  { key: "motion", group: "localAi", label: "Motion & animation" },
];

export function checkInventory(settings: ScanSettings, policy: ScanPolicy): CheckItem[] {
  return CHECKS.filter((check) => !isFixed(policy, switchField(check.key))).map((check) => ({
    key: check.key,
    group: check.group,
    label: check.label,
    on:
      switchOn(settings, check.key) &&
      // The vision model only reviews images OCR found text in.
      !(check.key === "vision" && !switchOn(settings, "ocr")),
  }));
}

/** "N of M on" for one group, or for every check when `group` is omitted. */
export function checkCount(
  settings: ScanSettings,
  policy: ScanPolicy,
  group?: CheckGroup,
): { on: number; total: number } {
  const items = checkInventory(settings, policy).filter((item) => !group || item.group === group);
  return { on: items.filter((item) => item.on).length, total: items.length };
}

/**
 * What "Quick retry" on a failed scan runs: the public defaults with
 * Click-Through off, so it finishes fast enough to show whether the site
 * can be scanned at all. It keeps only the address and the WCAG version of
 * the scan it retries; "Edit settings and retry" is the path that keeps
 * everything else.
 */
export function quickRetrySettings(url: string, wcagVersion: ScanSettings["wcag_version"]): ScanSettings {
  // Click-Through and the form error check off: both press controls, and
  // this retry is meant to finish fast and show whether the site scans.
  return {
    ...PUBLIC_DEFAULTS,
    url,
    wcag_version: wcagVersion,
    skip_interaction: true,
    let_buttons_send: false,
    skip_forms: true,
    send_empty_forms: false,
  };
}

/**
 * A previous scan's settings, laid over this mode's defaults. The snapshot
 * holds scan settings only (the server builds it from an allow-list); the
 * authorization and image-storage confirmations and any sign-in stay with
 * the person, who gives them again. Out-of-range values are kept as they
 * were so validation can name them instead of silently changing them.
 */
export function settingsFromSnapshot(snapshot: ScanSettingsSnapshot, policy: ScanPolicy): ScanSettings {
  const settings = { ...policy.defaults, ...snapshot.settings };
  // A browser this form no longer lists falls back to the default (Chrome
  // on this computer) rather than to a choice the Select cannot show.
  if (!knownChoice(settings.user_agent_choice)) {
    settings.user_agent_choice = DEFAULT_USER_AGENT_CHOICE;
    settings.user_agent = "";
  }
  return applyPolicy(settings, policy);
}
