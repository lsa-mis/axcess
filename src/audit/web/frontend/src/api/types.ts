import type { HiddenCause } from "../../../../rules/hidden_at_load.js";

/**
 * Shared types for the /api/* surface the FastAPI backend exposes.
 * Keep these in sync with the Pydantic response models in
 * ``src/audit/web/server.py``.
 */

export type Severity = "critical" | "major" | "minor" | "info";

export type FindingStatus =
  | "new"
  | "reviewing"
  | "in_progress"
  | "remediated"
  | "accepted_risk"
  | "false_positive";

export type Classification =
  "essential" | "informational" | "logo" | "decorative" | "no_meaningful_text";

export type ScanStatus = "running" | "completed" | "failed" | "interrupted";

export interface ScanSummary {
  id: number;
  /** Where the scan started. Scan again and Continue scan use it. For an
   *  address with wildcards it is one site of many: name the report by
   *  `address`. */
  seed_url: string;
  /** The address as it was typed, for every place that names the report:
   *  `https://*.mheducation.com/` for an address with wildcards, the start
   *  address for every other report (audit/web/server.py,
   *  _scan_row_to_summary). Every screen names a report by this, so a
   *  report has one name everywhere and matches its row in Reports (WCAG
   *  2.2 SC 3.2.4 Consistent Identification, Level AA). Rejected: naming
   *  it by `seed_url`, which called a scan of every site under
   *  mheducation.com "mheducation.com", a different scan (the developer,
   *  2026-12-21). */
  address: string;
  /** The site this report is of: the `site_url` of its row in Reports. An
   *  address with wildcards is its pattern's site (comparison.site_scope). */
  site_url: string;
  status: ScanStatus;
  page_count: number;
  /** DOM states reached by operating controls, menus opened, dialogs shown,
   *  tabs switched. A page count alone understates an application whose
   *  content mostly does not exist until something is used. */
  dom_state_count: number;
  finding_count: number;
  /** The rule checks that checked at least one page, in this order; null
   *  (or absent, from an older server) when the scan did not record it. */
  rule_checks?: RuleCheck[] | null;
  started_at: string | null;
  finished_at: string | null;
  /** Not finished: Axcess closed mid-scan with addresses still waiting, so
   *  Continue scan can carry the same report on (audit/web/continuing.py).
   *  Absent from an older server: read as false. */
  can_continue?: boolean;
  /** Running, and waiting for its site to answer again after the connection
   *  was lost (audit/crawler/connection.py). Absent from an older server:
   *  read as false. */
  waiting_for_connection?: boolean;
  /** Running, and waiting for a person to pass a bot check in the scan's window. */
  waiting_for_bot_check?: boolean;
  /** The start address had a user:password@, which Axcess does not keep
   *  after a scan, so Continue scan asks for it again (review M5).
   *  Absent from an older server: read as false. */
  start_address_sign_in?: boolean;
  /** What a person signs in to before Continue scan can carry this
   *  unfinished report on: the site or Google, in a window, or the start
   *  address. Null when nothing; absent from an older server. */
  continue_sign_in?: "site" | "google" | "address" | null;
}

/** `POST /api/scans/{id}/continue`: the start address's sign-in, given again
 *  for a report that had one (`ContinueScanRequest` in
 *  audit/web/continuing.py). Never stored. */
export interface ContinueScanSignIn {
  user_name: string;
  password: string;
}

/** `POST /api/scans/{id}/continue`: what this run does (`ContinueScanRequest`
 *  in audit/web/continuing.py). A limit left out is the report's own. */
export interface ContinueScanChoices {
  visit_pages: boolean;
  check_documents: boolean;
  /** The most pages this run adds. */
  max_pages?: number;
  all_pages?: boolean;
  max_depth?: number;
  max_documents?: number;
  all_documents?: boolean;
  /** Sign in to Google first, for the Google files (New scan's "Sign in to
   *  Google for Google files"). Needs `check_documents`. */
  google_sign_in?: boolean;
  /** Where the browser that loads the pages is for this run; left out, the
   *  report's own. Only with `visit_pages`. */
  browser_window?: BrowserWindowChoice;
}

/** New scan's "Scanning browser window" choices (`BrowserWindow` in
 *  newScan/scanPolicy.ts, `continuing.BrowserWindow`). */
export type BrowserWindowChoice = "hidden" | "shown" | "minimized";

/** Whose bot check stopped a page (`render_detect.BotCheckService`). */
export type BotCheckService = "cloudflare" | "aws_waf" | "datadome" | "other";

/** Why a saved page was not scanned (`load_problems.PageReason`). */
export type PageReason =
  | "bot_check"
  | "sign_in"
  | "timed_out"
  | "connection_failed"
  | "not_loaded"
  | "too_many_requests"
  | "server_error"
  | "not_found"
  | "access_refused"
  | "error_status";

/** Pages a report saved but could not scan, for one reason
 *  (`continuing.NotScannedCount`). */
export interface NotScannedCount {
  reason: PageReason;
  bot_check: BotCheckService | null;
  pages: number;
  /** Whether Continue scan tries these pages again. */
  tried_again: boolean;
}

/** `POST /api/scans/{id}/continue`: the run started, or, with
 *  `google_sign_in`, the Google sign-in to finish first. */
export type ContinueScanResult =
  | { scan_id: number; google_sign_in?: undefined; local_sign_in?: undefined; waiting?: undefined }
  | { scan_id?: undefined; google_sign_in: GoogleSignInState; local_sign_in?: undefined; waiting?: undefined }
  | { scan_id?: undefined; google_sign_in?: undefined; local_sign_in: LocalSignInState; waiting?: undefined }
  | ScanWaitingResult;

/** One scan waiting to start after the running one (`WaitingScanView` in
 *  audit/web/scan_queue.py). It has no report yet: it gets one when it
 *  starts. The line is kept when Axcess quits, and its first scan starts
 *  when Axcess opens again. */
export interface WaitingScan {
  /** The waiting scan's own number, for cancelling it. Not a report number. */
  id: number;
  /** The address as it was typed, without any user name or password. */
  address: string;
  /** The report a Continue scan adds to; null for a new report. */
  continues_report: number | null;
  /** 1 starts next, when the running scan ends. */
  place: number;
  added_at: string;
  /** False when its start address has a user name and password: Axcess
   *  never saves those (review M5), so it forgets this scan if it quits. */
  kept_if_axcess_quits: boolean;
}

/** `GET /api/scan-queue` (`ScanQueueView`): the scan running now and the
 *  scans waiting after it, in order. */
export interface ScanQueue {
  running_scan_id: number | null;
  running_address: string | null;
  /** The running scan was cut off when Axcess closed, and carried on by
   *  itself when Axcess opened again. */
  running_carried_on?: boolean;
  waiting: WaitingScan[];
  max_waiting: number;
}

/** `POST /api/scans` or `/api/scans/{id}/continue` while another scan
 *  runs (202, `WaitingAdded`): nothing started, so no report number yet. */
export interface ScanWaitingResult {
  scan_id: null;
  google_sign_in?: undefined;
  local_sign_in?: undefined;
  waiting: WaitingScan;
}

/** Pages found this many clicks from the start page. */
export interface DepthCount {
  depth: number;
  pages: number;
}

/** What Continue scan can add to one report, and the limits it starts from
 *  (`ContinueOptions` in audit/web/continuing.py). */
export interface ContinueOptions {
  /** Made by a sign-in scan: Continue scan opens the sign-in window again. */
  site_sign_in: boolean;
  /** Found within the link depth and not visited: over the page limit, or
   *  not reached before the scan ended. */
  pages_waiting: number;
  /** Pages tried again with the pages: those whose checks failed, and those
   *  saved as not loaded where trying again may help (no answer, a "not
   *  now" answer, a bot check). */
  pages_failed: number;
  /** Every page saved but not scanned, by reason, most first. Absent from
   *  servers before 2026-12-19. */
  pages_not_scanned?: NotScannedCount[];
  /** The report's latest "Scanning browser window". Absent from servers
   *  before 2026-12-19. */
  browser_window?: BrowserWindowChoice;
  /** Sitemaps the report's pages point to that no run read yet; the run
   *  reads them first. Absent from servers before 2026-12-19. */
  sitemaps_not_read?: number;
  /** Found beyond the link depth, by depth. */
  pages_beyond_depth: DepthCount[];
  documents: {
    /** Over the scan's "Maximum documents to download". */
    limit: number;
    /** Not checked before the scan ended, or the check ran into an error. */
    not_checked: number;
    /** The download got no answer in time. */
    timed_out: number;
    /** Waiting to be checked when Axcess closed mid-scan. */
    waiting: number;
    /** Google files that need a Google sign-in; only a run signed in to
     *  Google checks them again. Absent from servers before 2026-12-19. */
    google_sign_in?: number;
  };
  /** Whether the report checked documents at all. */
  documents_checked: boolean;
  /** The report was signed in to Google for its Google files. */
  google_sign_in_used: boolean;
  /** The report's latest limits; null means no limit. */
  max_pages: number | null;
  max_depth: number;
  max_documents: number | null;
  /** The start address had a user name and password, asked for again. */
  sign_in_needed: boolean;
}

/** One run of a scan (`ScanRun` in audit/db/scan_runs.py): the first, then
 *  one for each time Continue scan carried the report on. */
export interface ScanRun {
  run: number;
  started_at: string | null;
  /** Null for the latest run while it runs. */
  finished_at: string | null;
  ended: ScanEndReason;
  /** Null means no limit; 0 means the run checked documents only. */
  page_limit: number | null;
  depth_limit: number | null;
  /** Null means no limit. */
  document_limit: number | null;
  pages_at_start: number;
  pages_added: number;
}

/** A rule check by its pipeline key (labels: RULE_CHECK_TOOL in lib/terms.ts). */
export type RuleCheck = "axe" | "alfa";

/** Every public report of one site (normalized seed scope), newest first.
 *  The headline numbers come from `most_recent_report` only: an
 *  interrupted or failed crawl holds partial evidence. */
export interface SiteGroup {
  site_url: string;
  scan_count: number;
  report_count: number;
  most_recent: ScanSummary;
  most_recent_report: ScanSummary | null;
  /** Unified issue groups in `most_recent_report`; null when there is none. */
  most_recent_report_issue_count: number | null;
  /** Occurrences across those issues (the Issues page's total); null when there is none. */
  most_recent_report_occurrence_count: number | null;
  /**
   * The same two counts for the levels the Issues page shows when it opens.
   * Optional: absent from a response cached before the fields existed.
   */
  most_recent_report_shown_issue_count?: number | null;
  most_recent_report_shown_occurrence_count?: number | null;
  scans: ScanSummary[];
}

/**
 * One completed report's counts, from `GET /api/scans/{id}/issue-counts`.
 * Data names: `issue_count` is rows of the Issues table ("issue types"
 * on screen); `occurrence_count` is every place they appear ("issues").
 */
export interface ScanIssueCounts {
  issue_count: number;
  occurrence_count: number;
  /**
   * The same two counts for the levels the Issues page shows when it opens.
   * Optional: absent from a response cached before the fields existed.
   */
  shown_issue_count?: number;
  shown_occurrence_count?: number;
}

export interface ScanProgress {
  /**
   * Pipeline stage derived from queue state; never an estimated percentage.
   * "waiting_for_connection": the site stopped answering mid-scan and the
   * scan waits for it (audit/crawler/connection.py).
   * "reading_sitemaps": no page is being checked, and the crawl reads the
   * site's sitemaps for more pages; it goes on past the page limit
   * (_read_folder_sitemaps in audit/crawler/orchestrator.py).
   */
  stage:
    | "starting"
    | "scanning"
    | "waiting_for_connection"
    | "waiting_for_bot_check"
    | "reading_sitemaps"
    | "preparing_report";
  /** All crawl jobs discovered so far. This may grow as new links are found. */
  discovered: number;
  completed: number;
  pending: number;
  leased: number;
  failed: number;
  images_seen: number;
  rendered_pages: number;
  static_pages: number;
  eta: {
    state: "estimating" | "range" | "waiting" | "sitemaps" | "finalizing";
    min_seconds: number | null;
    max_seconds: number | null;
    based_on_pages: number;
  };
  /**
   * Set only while the scan waits for its site to answer: the site's host,
   * when the connection was lost, and how often the scan checks it.
   * Absent from an older server.
   */
  connection?: ScanConnectionWait | null;
  /**
   * Set only while the scan waits for a person to pass a bot check in its
   * browser window (src/audit/crawler/bot_check_pause.py).
   */
  bot_check?: ScanBotCheckWait | null;
  recent_pages: {
    url_normalized: string;
    status_code: number | null;
    render_mode: string;
    fetched_at: string | null;
  }[];
  /**
   * URLs currently leased by a worker, the things being fetched *right
   * now*, not yet recorded in the pages table. Useful for live activity.
   */
  in_flight_pages: {
    url: string;
    depth: number;
    attempts: number;
    lease_until: string | null;
  }[];
  /**
   * The progress page's pages-by-checks rows: pages being checked, then the
   * latest checked, then the next few waiting. Optional for a server that
   * predates it.
   */
  page_checks?: ScanPageChecks[];
}

/** A running scan waiting for its site to answer again (`ScanProgress.connection`). */
export interface ScanConnectionWait {
  host: string;
  /** When the connection was lost, as an ISO 8601 time. */
  since: string;
  check_every_seconds: number;
}

/** A running scan waiting for a person at a bot check (`ScanProgress.bot_check`). */
export interface ScanBotCheckWait {
  /** The page that met the check, in front in the scan's window. */
  url: string;
  /** Whose check it is, when its page or answer names it. */
  service: BotCheckService | null;
  /** Since when, as an ISO 8601 time. */
  since: string;
}

/** Where one check stands on one page of a running scan. */
export type PageCheckState = "waiting" | "running" | "done" | "not_run";

export interface ScanPageChecks {
  url: string;
  state: "checking" | "checked" | "waiting";
  /**
   * Each check the crawl follows, keyed as `ScanMethodCoverage.key`. Empty
   * when the crawl's process has no record of the page (a command-line scan,
   * or a restart): the row then has only the page's own state.
   */
  checks: Partial<Record<string, PageCheckState>>;
}

/**
 * Pages a scan found but did not visit, by reason. Counted when the crawl
 * ends (src/audit/db/crawl_coverage.py); null for a scan from before they
 * were counted, or one still running.
 */
export interface UnvisitedCounts {
  /** Within the link depth, left out because the scan reached its page limit. */
  page_limit: number;
  /** Found only more clicks from the start page than the link depth allows. */
  depth_limit: number;
  /** Refused by the site's robots.txt or by the blocked addresses (sign-out links). */
  blocked: number;
  /** Within the limits, not reached before the scan was stopped or failed. */
  stopped: number;
}

/** How a scan ended: ``all_found`` visited every page its limits allowed,
 *  ``page_limit`` stopped at the page limit chosen for it. */
export type ScanEndReason = "running" | "all_found" | "page_limit" | "stopped" | "failed";

export interface ScanCoverage {
  ended: ScanEndReason;
  /** Pages the scan found: every in-scope page it learned of from a link or
   *  a sitemap, visited or not. For a report from before
   *  ``counts_known_pages``, only the pages it queued. Null when not
   *  recorded. */
  pages_found: number | null;
  /** Pages found counts every page the scan learned of, including pages
   *  past its limits and pages only a sitemap listed. False for an older
   *  report, whose pages found are the pages it queued. */
  counts_known_pages: boolean;
  pages_visited: number;
  /** The page limit chosen; null means no limit. */
  page_limit: number | null;
  depth_limit: number | null;
  /** Why the pages found were not visited; null when not counted. */
  unvisited: UnvisitedCounts | null;
  /** Each run, first to latest (migration 0053). Absent from an older
   *  server: read as one run. */
  runs?: ScanRun[];
}

export interface ScanDetail extends ScanSummary {
  error_count: number;
  failure_reason: string | null;
  /** Axcess's own plain-words note on how a completed scan ran, such as a
   *  sign-in scan that went back to one tab. Null when there is nothing to
   *  say. */
  scan_note: string | null;
  by_severity: Record<Severity, number>;
  /** The latest earlier report of the same site: What changed's default
   *  baseline. Null on a site's first report. */
  previous_scan_id: number | null;
  /** Another report of the same site exists, earlier or later, so this
   *  report offers Compare reports. */
  has_other_reports: boolean;
  /** How much of the site this scan covered, as facts rather than a
   *  "partial" or "full" label (src/audit/db/reports.py, ScanCoverage). */
  coverage: ScanCoverage;
  /** What Continue scan can add; null while the scan runs or for a
   *  protected report. Absent from an older server. */
  continuing?: ContinueOptions | null;
  blocked: null | {
    status_code: number;
    title: string | null;
    seed_url: string;
    page_count: number;
    /** The start page was a bot check's page (Cloudflare's "Just a
     *  moment..."). Absent from servers before 2026-12-19. */
    bot_check?: boolean;
    bot_check_service?: BotCheckService | null;
  };
  progress: ScanProgress | null;
  /** Pages on which axe successfully ran. Always ≤ page_count. */
  axe_pages_scanned: number;
  /** Total axe-core violation rows for the scan, across all pages. */
  axe_violations_total: number;
  /** Pages for which the optional Alfa ACT engine completed a local capture. */
  alfa_pages_scanned: number;
  /** Deterministic Alfa failed outcomes retained as findings. */
  alfa_failed_total: number;
  /** Alfa `cantTell` outcomes retained as expert-review leads. */
  alfa_cant_tell_total: number;
  /**
   * Coverage truth: which detection methods were enabled for this scan,
   * derived server-side from the stored scan config + counters. Lets
   * the detail page flag partial / static-only runs at a glance.
   */
  methods_used: ScanMethodCoverage[];
  /** The WCAG version this scan was audited against. Scans stored before the
   *  setting existed ran, and report, WCAG 2.2. */
  wcag_version: WcagVersion;
  /** Present only for an identity-authorized protected report. */
  protection?: {
    mode: "protected";
    status: ProtectedScanStatus;
    environment: ProtectedScanEnvironment;
    data_classification: ProtectedDataClassification;
    evidence_available: boolean;
    cleanup_at: string | null;
  };
}

export type ScanMethodState =
  | "not_selected"
  | "waiting"
  | "running"
  | "checked"
  | "partial"
  | "not_run"
  | "coverage_unknown";

/** Configuration plus durable evidence that one scan method actually ran. */
export interface ScanMethodCoverage {
  key:
    | "rendered"
    | "axe"
    | "alfa"
    | "image"
    | "semantic"
    | "keyboard"
    | "focus"
    | "responsive"
    | "visual"
    | "interaction"
    | "forms"
    | "markup"
    | "documents"
    | "search";
  label: string;
  /** Kept for compatibility: means selected/configured, not completed. */
  enabled: boolean;
  state: ScanMethodState;
  result: string;
  checked_count: number;
  total_count: number;
  unit: "page" | "image" | "state" | "document";
  verb: "rendered" | "checked" | "analyzed" | "reviewed";
  coverage_known: boolean;
  description: string;
  caveat: string;
}

export interface FindingListItem {
  id: number;
  severity: Severity;
  priority_score: number;
  status: FindingStatus;
  vlm_classification: Classification | null;
  ocr_text: string | null;
  src_url_canonical: string;
  src_url_short: string;
  content_hash: string | null;
  has_svg_text: boolean;
  mime: string | null;
  width: number | null;
  height: number | null;
  sample_alt: string | null;
  sample_page: string | null;
}

export interface FindingOccurrence {
  page_id: number;
  page_url: string;
  alt_text: string | null;
  above_fold: boolean;
}

export interface FindingDetail {
  id: number;
  scan_id: number;
  severity: Severity;
  status: FindingStatus;
  priority_score: number;
  wcag_criterion: string;
  remediation_hint: string | null;
  content_hash: string | null;
  blob_path: string | null;
  mime: string | null;
  width: number | null;
  height: number | null;
  has_svg_text: boolean;
  src_url_canonical: string;
  ocr_text: string | null;
  ocr_confidence: number | null;
  vlm_classification: Classification | null;
  vlm_rationale: string | null;
  occurrences: FindingOccurrence[];
}

export interface FindingsPage {
  findings: FindingListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface Pagination {
  page: number;
  page_size: number;
}

export interface FindingsFilter extends Pagination {
  severity?: Severity | "";
  status?: FindingStatus | "";
  classification?: Classification | "";
  q?: string;
}

export interface ScopePreview {
  normalized_url: string;
  host: string;
  path_prefix: string;
  auto_slash_added: boolean;
  whole_host: boolean;
  error: string | null;
  /**
   * An address with wildcards (`audit.web.start_address`): the site name
   * pattern, such as "*.bus.umich.edu". Null for a plain address, and then
   * the fields below are false or null.
   */
  pattern: string | null;
  /** The pattern starts with "*.": "Follow links to subdomains" is on. */
  subdomains: boolean;
  /** The pattern ends with ".*": any ending, such as .com or .org. */
  any_ending: boolean;
  /** The site a pattern names to start at ("bus.umich.edu"), or null. */
  start_host: string | null;
  /** The pattern names no one site: the form asks where to start. */
  needs_start_at: boolean;
  /** What is wrong with the Start at sent, or null. */
  start_at_error: string | null;
  /** A site shaped like the pattern, for the Start at hint, or null. */
  start_example: string | null;
}

export interface LocalAnalysisCapability {
  /** Desktop's saved AI choice; absent on shared-server installs. */
  ai_enabled?: boolean;
  ocr: {
    available: boolean;
    engine: string;
    language: string;
    bundled_in_desktop: boolean;
  };
  /** The model service; named for Ollama, it means whichever runs. */
  ollama: { reachable: boolean; service?: AiService };
  vision: {
    available: boolean;
    model: string;
    installed_size_bytes: number | null;
    reason: string | null;
  };
  semantic: {
    available: boolean;
    models: string[];
    ready_models: string[];
    missing_models: string[];
    checks_per_page: number;
    reason: string | null;
  };
}

export interface SearchTarget { by: "label" | "selector"; target: string; }
export interface SearchField extends SearchTarget { value: string; kind: "text" | "select"; }
export interface SearchConfig {
  confirmed: boolean;
  page_url: string;
  fields: SearchField[];
  submit: SearchTarget | null;
  results_selector: string;
  next_button: SearchTarget | null;
  max_result_pages: number;
  max_results: number;
  timeout_ms: number;
}

/** WCAG version a scan checks against. 2.1 is the default (the current U-M
 *  standard); the server rejects anything else. */
export type WcagVersion = "2.1" | "2.2";

/** May the axcess command and AI agents use reports made with a sign-in? */
export interface ProgramAccess {
  sign_in_reports: boolean;
}

/** Is the axcess command in the person's terminal? (audit.terminal_command) */
export interface TerminalCommand {
  /** Only the installed app has the command to add. */
  available: boolean;
  added: boolean;
  /** Where it is, or would be: a file, or on Windows a folder. */
  where: string | null;
  /** What the person needs to know, in plain words. */
  note: string | null;
  /** What turning it on does on this computer, in one sentence. */
  does: string | null;
}

export interface NewScanPayload {
  search?: SearchConfig | null;
  url: string;
  /** For an address with wildcards that names no one site: where to start. */
  start_at: string;
  max_pages: number;
  /**
   * No page limit: the scan ends when it runs out of pages in scope within
   * the link depth. `max_pages` then only keeps the form's value.
   */
  all_pages: boolean;
  max_depth: number;
  rps: number;
  workers: number;
  include_subdomain: boolean;
  whole_host: boolean;
  ignore_robots: boolean;
  skip_ocr: boolean;
  skip_vlm: boolean;
  /**
   * Opt-OUT fast path: fetch pages with plain HTTP instead of rendering
   * each one in Playwright. Disables the axe, keyboard, and responsive
   * checks on statically-fetched pages, full rendering is the default
   * because three of the four pipelines need a live DOM.
   */
  static_only: boolean;
  /** Show Axcess' Playwright page navigation on the computer running Axcess. */
  show_browser: boolean;
  /**
   * With `show_browser`: keep the browser's windows minimized ("Open but
   * minimized"). Ignored without `show_browser`.
   */
  minimize_browser: boolean;
  /** DOM rule engine selection. `both` retains distinct evidence per engine. */
  scan_engine: "axe" | "alfa" | "both";
  /** Skip clicking controls and re-running axe in newly revealed DOM states. */
  skip_interaction: boolean;
  skip_keyboard: boolean;
  skip_responsive: boolean;
  /** Skip local-AI review of contextual criteria such as link purpose. */
  skip_semantic: boolean;
  /** Skip the deterministic focus-obscured browser probe. */
  skip_focus: boolean;
  /** Skip the page code check, which reads the rendered page code after axe.
   *  On unless chosen off; the server treats a missing value as on. */
  skip_markup: boolean;
  /** Skip the document check: listing the files the pages link to (the
   *  Documents tab) and checking each PDF. On unless chosen off; the server
   *  treats a missing value as on. Never in a sign-in scan. */
  skip_documents: boolean;
  /** Sign in to Google for the Google files the pages link to (2026-11-26):
   *  a Google window opens before the scan (in a sign-in scan, after the
   *  site sign-in), and the document check uses that sign-in only. Off
   *  unless chosen, and only with the document check on. */
  google_sign_in: boolean;
  /** "Maximum documents to download" (2026-12-18): the most documents the
   *  document check downloads. Every document found is still listed. */
  max_documents: number;
  /** "Download every document it finds": no document limit.
   *  `max_documents` then only keeps the form's value. */
  all_documents: boolean;
  /** Skip motion and vision-assisted visual probes. */
  skip_visual: boolean;
  /** Skip the form error check (WCAG 3.3.1). Off unless chosen. */
  skip_forms: boolean;
  /** Let the buttons Click-Through presses send anything. Off unless
   *  chosen; counts only when Click-Through is on. */
  let_buttons_send: boolean;
  /** Let that check send a form to the site when every field is empty, and
   *  judge the page the site sends back. Off unless chosen; counts only
   *  when the check is on. */
  send_empty_forms: boolean;
  /**
   * Do not persist each page's rendered HTML snapshot. Keeps the report
   * database smaller; the Page inspector then re-renders the live page on
   * demand instead of opening the stored capture.
   */
  skip_rendered_storage: boolean;
  axe_level: "A" | "AA" | "AAA";
  wcag_version: WcagVersion;
  /**
   * Which browser name (user agent) the scan sends: "axcess" for Axcess's
   * own, an id from `components/newScan/userAgents.ts`, or "custom".
   * Public scans only; a sign-in scan always sends Axcess's own.
   */
  user_agent_choice: string;
  /**
   * In the form: the text typed for "custom". In the payload: the exact
   * string to send for any choice but "axcess" (see `publicPayload`). Always
   * empty in a settings snapshot: a typed name is never sent back.
   */
  user_agent: string;
}

/**
 * `GET /api/scans/{id}/settings`: the settings a finished, failed or
 * stopped scan ran with, in the New scan form's own shape, so the form can
 * start again from them. Built server-side from an allow-list of scan
 * settings: it never carries a password, cookie, token, sign-in session,
 * the post-sign-in landing URL, or the authorization and image-storage
 * confirmations, and the address has any `user:password@` removed.
 */
export interface ScanSettingsSnapshot {
  scan_id: number;
  /** Which New scan tab the settings belong to. */
  mode: "public" | "login";
  settings: NewScanPayload;
}

// ---------------------------------------------------------------
// Protected (manual-authentication) scans.
//
// These fields intentionally describe authorization and the narrow,
// pre-approved scope only. They must never be extended with passwords,
// cookies, storageState, bearer headers, recovery codes, or other session
// material: the companion owns those secrets locally and only for the
// active browser session.
// ---------------------------------------------------------------

export type ProtectedScanEnvironment = "staging" | "production";
export type ProtectedDataClassification =
  "internal" | "sensitive" | "restricted";
export type ProtectedScanEngine = "axe" | "alfa" | "both";
export type ProtectedScanStatus =
  | "awaiting_authentication"
  | "running"
  | "authentication_required"
  | "completed"
  | "failed"
  | "interrupted";

export interface ProtectedScanCapability {
  available: boolean;
  reason: string | null;
  /** Direct headed-browser flow, available only from the loopback Axcess UI. */
  local_available: boolean;
  local_reason: string | null;
  authentication: "manual";
  supported_sign_in: ["password", "mfa"];
  requirements: string[];
}

export interface LocalLoginScanPayload {
  search?: SearchConfig | null;
  seed_url: string;
  /** As in `NewScanPayload`. */
  start_at: string;
  /** Exact HTTPS origins used only while the auditor completes sign-in. */
  approved_auth_origins: string[];
  authorization_acknowledged: true;
  max_pages: number;
  /** No page limit; `max_pages` then only keeps the form's value. */
  all_pages: boolean;
  max_depth: number;
  rps: number;
  /** Concurrent authenticated tabs; the local login API caps this at eight. */
  workers: number;
  whole_host: boolean;
  include_subdomain: boolean;
  ignore_robots: boolean;
  /** Load page code without scripts, through the signed-in browser. */
  static_only: boolean;
  /** Keep the signed-in browser visible instead of transferring to headless Chromium. */
  show_browser?: boolean;
  /** With `show_browser`: scan in the signed-in browser, kept minimized. */
  minimize_browser?: boolean;
  /** DOM rule engines run against the signed-in application scope. */
  scan_engine: ProtectedScanEngine;
  axe_level: "A" | "AA" | "AAA";
  wcag_version: WcagVersion;
  /** Skip clicking controls and re-running axe in newly revealed DOM states. */
  skip_interaction: boolean;
  skip_keyboard: boolean;
  skip_responsive: boolean;
  skip_focus: boolean;
  skip_markup: boolean;
  skip_documents: boolean;
  /** "Sign in to Google for Google files": a second, separate Google window
   *  after the site sign-in, for the document check only. Needs the document check. */
  google_sign_in: boolean;
  /** As in `NewScanPayload`. */
  max_documents: number;
  /** As in `NewScanPayload`. */
  all_documents: boolean;
  skip_semantic: boolean;
  skip_visual: boolean;
  skip_forms: boolean;
  send_empty_forms: boolean;
  let_buttons_send: boolean;
  user_agent_choice: string;
  /** The exact browser name to send; empty for Axcess's own. */
  user_agent: string;
  skip_ocr: boolean;
  skip_vlm: boolean;
  /** Do not persist rendered-page snapshots; the Page inspector re-renders. */
  skip_rendered_storage: boolean;
  /** Required before protected images or extracted text are stored locally. */
  image_analysis_acknowledged: boolean;
}

/**
 * A sign-in in progress: the person is signing in, and no scan exists yet.
 * `cancelled`, `expired` and `failed` say why one ended; the server keeps
 * only that word for a few recent IDs, never the site or the sign-in.
 */
export type LocalSignInStatus =
  | "opening_browser"
  | "awaiting_authentication"
  | "cancelled"
  | "expired"
  | "failed";

/** `GET /api/local-sign-ins/{id}` and the create, cancel and reopen responses. */
export interface LocalSignInState {
  /** The sign-in's own ID. It is not a scan ID. */
  sign_in_id: string;
  status: LocalSignInStatus;
  /** The host the person is signing in to, for example "accessibility.umich.edu". */
  site: string | null;
  /** Whether a sign-in window is open on this computer. */
  window_open: boolean;
  error: string | null;
  /** How long Axcess keeps the sign-in after its window closes. */
  keep_minutes: number;
  /** Seconds until Axcess forgets it; null while the window is open. */
  forget_in_seconds: number | null;
  /** True when a create request found this sign-in already waiting. */
  already_waiting: boolean;
  /** The settings this sign-in will scan with, to refill New scan. */
  settings: NewScanPayload | null;
  /** The report this sign-in continues; null for a new scan. */
  continues_report?: number | null;
  /** The Google step of a sign-in with "Sign in to Google for Google files",
   *  once "next: sign in to Google" was pressed; null before that. */
  google: SignInGoogleStep | null;
}

/** The Google window of a sign-in scan (`server.SignInGoogleStep`). Never session data. */
export interface SignInGoogleStep {
  status: "opening_browser" | "awaiting_authentication" | "failed";
  /** Whether the Google window is open on this computer. */
  window_open: boolean;
  /** Why the Google window failed, in words; null otherwise. */
  error: string | null;
}

/**
 * A Google sign-in for a public scan's Google files, before the scan exists
 * (`POST /api/scans` with `google_sign_in`, then `/api/google-sign-ins/{id}`).
 * `cancelled`, `expired` and `failed` say why one ended. Never session data.
 */
export interface GoogleSignInState {
  sign_in_id: string;
  status: LocalSignInStatus;
  /** Whether the Google window is open on this computer. */
  window_open: boolean;
  error: string | null;
  /** How long Axcess keeps the sign-in after its window closes. */
  keep_minutes: number;
  /** True when the form was sent while this sign-in was already waiting. */
  already_waiting: boolean;
  /** The settings the scan will run with, to refill New scan. None for a
   *  sign-in that continues a report. */
  settings: NewScanPayload | null;
  /** The report this sign-in continues (Continue scan); null for a new scan. */
  continues_report?: number | null;
}

/** `POST /api/scans`: the new scan, or, with `google_sign_in`, the Google sign-in to finish first. */
export type CreateScanResult =
  | { scan_id: number; google_sign_in?: undefined; waiting?: undefined }
  | { scan_id?: undefined; google_sign_in: GoogleSignInState; waiting?: undefined }
  | ScanWaitingResult;

/** `GET /api/local-sign-ins/current`. */
/** `GET /api/google-sign-ins/current`: the Google sign-in waiting on this
 *  computer, if any (`server.CurrentGoogleSignInResponse`), as
 *  `CurrentLocalSignIn` is for a site sign-in. */
export interface CurrentGoogleSignIn {
  sign_in: GoogleSignInState | null;
}

export interface CurrentLocalSignIn {
  sign_in: LocalSignInState | null;
}

/** A sign-in scan that has started, from "I'm signed in, start scan" on. */
export type LocalLoginScanStatus =
  | "verifying_authentication"
  | "scanning"
  | "completed"
  | "failed"
  | "interrupted";

export interface LocalLoginScanState {
  scan_id: number;
  status: LocalLoginScanStatus;
  error: string | null;
  /** True once the login session has transferred to the headless scan browser. */
  browser_backgrounded?: boolean;
  /** True once the scan runs in the signed-in browser, kept minimized. */
  browser_minimized?: boolean;
  message?: string;
}

export interface ProtectedScanProgress {
  pages_indexed: number;
  issue_occurrences: number;
  axe_occurrences: number;
  alfa_failed_occurrences: number;
  alfa_review_occurrences: number;
  probe_occurrences: number;
}

/** Why a hosted sign-in scan could not check a page (`CompanionEvent`, src/audit/protected/models.py). */
export type ProtectedPageLeftOutReason =
  | "rendered_content_too_large"
  | "page_stopped_answering"
  | "error_status"
  | "not_html";

/** Why its image text check had no AI help. */
export type ProtectedAiOffReason = "socket_unavailable" | "loopback_required";

/** What a hosted sign-in scan could not check (`ProtectedLeftOut` in the same file): counts and fixed reasons only. */
export interface ProtectedLeftOut {
  pages: Record<ProtectedPageLeftOutReason, number>;
  /** Pages that were checked, but not by Alfa. */
  pages_without_alfa: number;
  /** Pages whose images were checked without AI help, and why. */
  pages_without_ai: number;
  ai_off_reason: ProtectedAiOffReason | null;
  /** Pages with an image about which the AI service gave no usable answer. */
  pages_ai_unanswered: number;
}

/**
 * Browser request for a protected-scan draft. Authentication happens only
 * in the local companion's headed browser after this request succeeds.
 */
export interface ProtectedScanPayload {
  seed_url: string;
  target_owner: string;
  environment: ProtectedScanEnvironment;
  data_classification: ProtectedDataClassification;
  /** Approval reference; the server records the verified proxy subject as requester. */
  authorized_by: string;
  authorization_acknowledged: boolean;
  least_privilege_account_acknowledged: boolean;
  /** Exact HTTPS origins; never wildcard host patterns or URL paths. */
  approved_target_origins: string[];
  /** Optional exact origins used only while the auditor manually signs in. */
  approved_auth_origins?: string[];
  /** Optional exact CDN/resource origins needed to render approved pages. */
  approved_cdn_origins?: string[];
  scan_engine: ProtectedScanEngine;
  /** Explicit opt-in; the server must independently verify loopback-only AI. */
  allow_local_ai?: boolean;
  /** Required when `allow_local_ai` is true. */
  local_ai_acknowledged?: boolean;
  /** Conservative protected-scan limits. The service supplies safe defaults. */
  max_pages?: number;
  max_depth?: number;
  rps?: number;
}

export interface ProtectedScanCreateResponse {
  scan_id: number;
  protection_status?: ProtectedScanStatus;
}

/** Non-secret status metadata returned to the protected scan UI. */
export interface ProtectedScanRecord {
  scan_id: number;
  protection_status: ProtectedScanStatus;
  target_owner: string;
  environment: ProtectedScanEnvironment;
  data_classification: ProtectedDataClassification;
  authorized_by: string;
  authorization_acknowledged: boolean;
  least_privilege_account_acknowledged: boolean;
  /** Exact origins remain only in the encrypted companion work specification. */
  target_origin_count: number;
  auth_origin_count: number;
  cdn_origin_count: number;
  /** Opaque HMAC tags permit safe scope correlation without exposing hosts. */
  target_scope_fingerprint: string | null;
  auth_scope_fingerprint: string | null;
  cdn_scope_fingerprint: string | null;
  allow_local_ai: boolean;
  local_ai_acknowledged: boolean;
  cleanup_at: string;
  evidence_purged_at: string | null;
  key_destroyed_at: string | null;
  is_evidence_available: boolean;
  created_at: string;
  updated_at: string;
  /** Page-anonymous progress counts; protected URLs and selectors never appear here. */
  progress: ProtectedScanProgress;
  left_out: ProtectedLeftOut;
}

/** Deliberately page-anonymous report card returned by the protected list. */
export interface ProtectedScanSummary {
  scan_id: number;
  protection_status: ProtectedScanStatus;
  environment: ProtectedScanEnvironment;
  data_classification: ProtectedDataClassification;
  page_count: number;
  issue_occurrences: number;
  cleanup_at: string;
  evidence_available: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProtectedScansResponse {
  reports: ProtectedScanSummary[];
}

/**
 * Opaque browser cache partition derived by the trusted identity proxy.
 *
 * It is deliberately not the proxy's subject, email address, user name, or
 * an authorization token. The SPA uses it only to discard protected data
 * when a shared browser tab changes proxy identity.
 */
export interface ProtectedIdentityContextResponse {
  subject_fingerprint: string;
}

/** Safe grouped index: never includes pages, URLs, selectors, or snippets. */
export interface ProtectedIssueIndexGroup {
  source_layer:
    | "axe"
    | "alfa"
    | "keyboard"
    | "responsive"
    | "focus"
    | "protected_image"
    | "unavailable";
  rule_id: string;
  wcag_sc: string | null;
  wcag_level: "A" | "AA" | "AAA" | null;
  impact: "critical" | "serious" | "moderate" | "minor" | null;
  engine_outcome: "failed" | "cant_tell" | null;
  occurrence_count: number;
  page_count: number;
}

export interface ProtectedIssueIndexResponse {
  scan_id: number;
  groups: ProtectedIssueIndexGroup[];
  manual_verification_required: boolean;
  evidence_available: boolean;
}

/** A pairing secret returned once when the companion enrollment is created. */
export interface ProtectedAgentEnrollmentResponse {
  enrollment_id: string;
  pairing_code: string;
  expires_at: string;
  companion_command: string;
  companion_run_command: string;
}

export interface ProtectedCompanionStartResponse {
  ok: boolean;
  protection_status: ProtectedScanStatus;
}

/** Non-secret re-run information for the one companion paired to a report. */
export interface ProtectedCompanionStatusResponse {
  companion: {
    enrollment_id: string;
    status: "claimed";
    companion_run_command: string;
  } | null;
}

/**
 * The protected manual-review boundary deliberately returns only static WCAG
 * guidance and the bounded outcome. It never exposes a free-text rationale,
 * page reference, evidence note, or result identifier.
 */
export interface ProtectedManualCheck {
  criterion: {
    sc: string;
    name: string;
    level: string;
    method: string;
    manual_check: string;
  };
  outcome: ManualOutcome;
  tested_at: string | null;
  updated_at: string | null;
}

export interface ProtectedManualChecksResponse {
  scan_id: number;
  checks: ProtectedManualCheck[];
}

export interface AlfaCapability {
  available: boolean;
  reason: string | null;
}

// ---------------------------------------------------------------
// WCAG axe-core findings (separate pipeline from 1.4.5 image-of-text).
// Sourced from the `page_a11y_findings` table; per-scan roll-up is
// served by /api/scans/{id}/a11y, drill-down by .../findings.
// ---------------------------------------------------------------

export type AxeImpact = "critical" | "serious" | "moderate" | "minor";
export type WcagLevel = "A" | "AA" | "AAA";
/** The independently recorded evidence source for a DOM rule finding. */
export type DetectionPipeline =
  | "axe"
  | "alfa"
  | "image"
  | "protected_image"
  | "semantic"
  | "keyboard"
  | "responsive"
  | "focus"
  | "visual"
  | "forms"
  | "markup";

export interface A11yRuleSummary {
  rule_id: string;
  pipeline: DetectionPipeline;
  impact: AxeImpact | null;
  help: string;
  help_url: string;
  violation_count: number;
  page_count: number;
}

export interface A11ySCGroup {
  wcag_sc: string | null; // null for best-practice (no SC)
  wcag_level: WcagLevel | null;
  violation_count: number;
  page_count: number;
  worst_impact: AxeImpact | null;
  rules: A11yRuleSummary[];
}

export interface A11yRollup {
  coverage: {
    pages_total: number;
    axe_pages_scanned: number;
    axe_violations_total: number;
    alfa_pages_scanned: number;
    alfa_failed_total: number;
    alfa_cant_tell_total: number;
  };
  by_level: { A: number; AA: number; AAA: number; best_practice: number };
  by_impact: Record<string, number>;
  by_status: Record<FindingStatus, number>;
  groups: A11ySCGroup[];
}

// ---------------------------------------------------------------
// Image-of-text findings (WCAG 1.4.5 pipeline) grouped by
// `(classification, alt_adequacy)`, every group shares one
// remediation hint. Served by /api/scans/{id}/findings/grouped.
// ---------------------------------------------------------------

export type AltAdequacy = "missing" | "inadequate" | "partial" | "adequate";

export interface GroupedFindingOccurrence {
  page_id: number;
  page_url: string;
  page_title: string | null;
  alt_text: string | null;
  above_fold: boolean;
  position: number;
  context_snippet: string | null;
  /** The address this page has for the image. */
  image_url: string;
}

export interface GroupedFinding {
  id: number;
  severity: Severity;
  status: FindingStatus;
  priority_score: number;
  classification: Classification | null;
  alt_adequacy: AltAdequacy;
  remediation_hint: string | null;
  ocr_text: string | null;
  ocr_confidence: number | null;
  vlm_rationale: string | null;
  /** The address at the first occurrence. Others can have their own. */
  image_url: string;
  content_hash: string;
  mime: string | null;
  has_svg_text: boolean;
  occurrences: GroupedFindingOccurrence[];
}

export interface FindingsGroup {
  classification: Classification | null;
  alt_adequacy: AltAdequacy;
  label: string;
  remediation_hint: string | null;
  finding_count: number;
  occurrence_count: number;
  severity_breakdown: Record<Severity, number>;
  status_breakdown: Partial<Record<FindingStatus, number>>;
  worst_severity: Severity;
  findings: GroupedFinding[];
}

export interface GroupedFindingsResponse {
  coverage: {
    finding_count: number;
    page_count: number;
    occurrence_total: number;
  };
  groups: FindingsGroup[];
}

// ---------------------------------------------------------------
// Unified Issues view (Siteimprove-style). Both pipelines collapsed
// to one IssueRow per "issue", served by /api/scans/{id}/issues.
// ---------------------------------------------------------------

export type ConformanceLabel = "A" | "AA" | "AAA" | "BP";
export type AbilityLabel = "vision" | "cognition" | "motor" | "hearing";
export type ReviewLane = "likely_barrier" | "measured" | "expert_review" | "informational";
export type EvidenceConfidence = "high" | "medium" | "low";
/** Which family of checks produced an issue's evidence (labels: lib/labels.ts). */
export type FindingType = "wcag" | "click_through" | "alt_text";

export interface WcagRef {
  sc: string;
  name: string | null;
}

export interface IssueRow {
  pipeline: DetectionPipeline;
  issue_key: string;
  title: string;
  conformance: ConformanceLabel;
  wcag_sc: string | null;
  wcag_name: string | null;
  responsibility: string;
  abilities_affected: AbilityLabel[];
  difficulty: string;
  occurrence_count: number;
  page_count: number;
  priority: number;
  impact: string | null;
  status_summary: Record<string, number>;
  detail_url: string;
  finding_ids: number[];
  review_lane: ReviewLane;
  evidence_confidence: EvidenceConfidence;
  evidence_summary: string;
  high_confidence_occurrence_count: number;
  // Inline expansion content, populated from rules/audit_report.yaml.
  // The Issues list cards surface what/why/how directly from these
  // fields without a second API call to the detail endpoint.
  description: string | null;
  why_matters: string | null;
  fix_steps: string[];
  acceptance: string | null;
  help_url: string | null;
  /** First three exact location samples; occurrence_count remains the total. */
  locations: IssueLocation[];
  /** The same element found again on later pages. The row reports each
   *  element once, on its first page, so the counts and finding_ids above
   *  exclude these repeats; the stored findings are unchanged. */
  repeat_finding_ids: number[];
  /** Extra pages those repeats reached beyond the pages listed. */
  repeat_page_count: number;
  /** In table order. A DOM rule group can be both "wcag" and
   *  "click_through": some occurrences were there at page load, others only
   *  after Click-Through operated a control. */
  finding_types: FindingType[];
  /** How many of occurrence_count only appeared after a control was used. */
  click_through_occurrence_count: number;
  /** Every other WCAG criterion the rule maps to, after wcag_sc (link-name:
   *  2.4.4, also 4.1.2). name is null where Axcess does not know the title. */
  also_wcag: WcagRef[];
}

export interface IssueLocation {
  page_id: number;
  page_url: string;
  page_title: string | null;
  target: string;
  context: string | null;
  evidence_url: string;
  /** The control operated before this markup existed; null when the finding
   *  was present at page load. Without it the URL alone does not show a
   *  defect that only appears once a menu is opened. */
  revealed_by: string | null;
  /** Blob hash of the scan-time screenshot with the location marked, when
   *  one was captured, lets the evidence expand inline in the Issues view. */
  screenshot_hash: string | null;
  /** Captured outerHTML of the flagged element, shown as escaped source in
   *  the inline inspector, never executed. Null when none was recorded. */
  html_snippet: string | null;
  /** For an image issue type, the address this page has for the image file;
   *  `target` is then a description, not a locator. Null for DOM rules. */
  image_url: string | null;
}

export interface IssuePage {
  page_id: number;
  page_url: string;
  page_title: string | null;
  occurrence_count: number;
  status_summary: Record<string, number>;
  /** Marked scan-time screenshots, one for each locatable captured instance. */
  screenshot_hashes: string[];
  /** Beside each of `screenshot_hashes`, in the same order, the picture from
   *  before the problem showed, or null. Only the form error check has one:
   *  the form before its submit press (the screenshot is after it). */
  before_screenshot_hashes: (string | null)[];
  /** The screenshots were taken with keyboard focus on the element (Focus
   *  Visible, in reports made since 2026-11-25), so the caption says so. */
  screenshots_focused: boolean;
  /** How many of `occurrence_count` a person has checked in the page
   *  inspector, with any answer. */
  checked_count: number;
}

export interface IssueDetail {
  row: IssueRow;
  pages: IssuePage[];
  description: string | null;
  why_matters: string | null;
  fix_steps: string[];
  verify_manual: string | null;
  verify_automated: string | null;
  acceptance: string | null;
  help_url: string | null;
  /** Numbered screen reader steps for each computer, when the issue type has them. */
  screen_reader_check: ScreenReaderCheck | null;
}

/** A text color and the background color behind it, as "#rrggbb". */
export type MeasuredColors = [text: string, background: string];

/** One element a person confirmed as a problem (`src/audit/repeat_groups.py`). */
export interface ConfirmedProblem {
  /** The first of `review_ids`: its number, where one is shown. */
  review_id: number;
  /** Every review on its element: what a repeat of it names. */
  review_ids: number[];
  page_id: number;
  page_url: string;
  page_title: string | null;
  /** What a person called it; "" when nobody has. */
  title: string;
  /** The element's own words, which stand in for a missing title. */
  words: string;
  kind: string;
  colors: MeasuredColors | null;
  a11y_finding_ids: number[];
  page_image_ids: number[];
  /** How many elements are marked as its repeats, by the ID of their page. */
  repeats: Record<string, number>;
}

/** The steps for one computer. A key to press is written `{Command}`. */
export interface ScreenReaderPlatform {
  id: string;
  name: string;
  intro: string | null;
  link_text: string | null;
  link_url: string | null;
  steps: string[];
}

/** One shared screen reader check (rules/screen_reader_checks.yaml). */
export interface ScreenReaderCheck {
  id: string;
  title: string;
  platforms: ScreenReaderPlatform[];
}

/**
 * What a person has decided about the whole report's occurrences in the page
 * inspector. The Export panel's files list only the ones in ``to_report``
 * (``review_counts`` in `src/audit/web/issues.py`). Those that are not a
 * problem are in none of these: the files do not mention them.
 */
export interface ReviewCounts {
  to_report: number;
  repeats: number;
  not_checked: number;
}

export interface IssuesResponse {
  rows: IssueRow[];
  conformance_counts: Record<ConformanceLabel, number>;
  responsibility_counts: Record<string, number>;
  abilities_counts: Record<AbilityLabel | string, number>;
  review_lane_counts: Record<ReviewLane, number>;
  /** Issue groups per finding type; a mixed group counts under each. */
  finding_type_counts: Record<FindingType, number>;
  occurrence_counts: {
    all_evidence: number;
    high_confidence: number;
  };
  total_unfiltered: number;
  /**
   * What the Issues page shows when it opens, and what it leaves out.
   * Counted over the whole report. Since 2026-11-13 the page opens on every
   * issue type, so the `hidden_*` counts are 0 (`default_view_counts` in
   * `src/audit/web/issues.py`).
   */
  default_view_counts?: {
    issue_types: number;
    occurrences: number;
    hidden_issue_types: number;
    hidden_occurrences: number;
  };
  /** Absent from a server started before the field existed. */
  review_counts?: ReviewCounts;
}

// ---------------------------------------------------------------
// WCAG axe findings grouped by *rule*, the fixing axis. Pairs with
// the by-SC rollup at /api/scans/{id}/a11y, which is the reporting axis.
// Served by /api/scans/{id}/a11y/by-rule.
// ---------------------------------------------------------------

export interface AlfaEvidenceDisplay {
  target_display?: string;
  engine_evidence_status?: "complete" | "truncated" | "recovered" | "unavailable";
  manual_review_hint?: string | null;
}

export interface A11yRuleGroupFinding extends AlfaEvidenceDisplay {
  id: number;
  pipeline: DetectionPipeline;
  engine_outcome: "failed" | "cant_tell" | null;
  page_id: number;
  page_url: string;
  page_title: string | null;
  target_selector: string;
  failure_summary: string | null;
  html_snippet: string | null;
  status: FindingStatus;
}

export interface A11yRuleGroup {
  rule_id: string;
  pipeline: DetectionPipeline;
  outcome_group: "failed" | "cant_tell" | null;
  impact: AxeImpact | null;
  help: string;
  help_url: string;
  wcag_sc: string | null;
  wcag_scs: string | null;
  wcag_level: WcagLevel | null;
  violation_count: number;
  page_count: number;
  status_breakdown: Record<FindingStatus, number>;
  engine_outcomes: { failed: number; cant_tell: number };
  /** Every occurrence, in table order. Its row: `api.getA11yByRuleFindings`. */
  finding_ids: number[];
}

export interface A11yByRuleResponse {
  coverage: {
    pages_total: number;
    axe_pages_scanned: number;
    axe_violations_total: number;
    alfa_pages_scanned: number;
    alfa_failed_total: number;
    alfa_cant_tell_total: number;
  };
  groups: A11yRuleGroup[];
}

export interface A11yDrillFinding extends AlfaEvidenceDisplay {
  id: number;
  pipeline: DetectionPipeline;
  engine_outcome: "failed" | "cant_tell" | null;
  rule_id: string;
  impact: AxeImpact | null;
  help: string;
  help_url: string;
  target_selector: string;
  failure_summary: string | null;
  html_snippet: string | null;
  status: FindingStatus;
  wcag_sc: string | null;
  wcag_level: WcagLevel | null;
  /** The control operated before this markup existed; null when the
   *  finding was present at page load. */
  revealed_by: string | null;
  /** Every control to operate, in order, ending with `revealed_by`; null at
   *  page load, and when the scan did not save them. */
  click_path: string[] | null;
  page_id: number;
  page_url: string;
  page_title: string | null;
}

/** `GET /api/scans/{id}/a11y/findings`: one page of one criterion's list. */
export interface A11yDrillPage {
  findings: A11yDrillFinding[];
  /** Every occurrence with the status asked for, not only this page's. */
  total: number;
  /** This criterion's occurrences in each status, whatever was asked for. */
  by_status: Record<FindingStatus, number>;
}

export interface DiffEntry {
  content_hash: string;
  url_normalized: string;
  image_id: number;
  severity: Severity | null;
  previous_severity: Severity | null;
  current_finding_id: number | null;
  previous_finding_id: number | null;
  current_status: FindingStatus | null;
  previous_status: FindingStatus | null;
}

export interface DiffReport {
  current_scan_id: number;
  compare_to_scan_id: number;
  counts: Record<"new" | "resolved" | "still_open" | "status_changed", number>;
  new: DiffEntry[];
  resolved: DiffEntry[];
  still_open: DiffEntry[];
  status_changed: DiffEntry[];
}

// --- Coverage & feature tracker (/api/tracking) ----------------------
// Mirrors src/audit/web/coverage_status.py. Status is one of the three
// strings below; the UI maps each to a badge tone.
export type TrackingStatus = "shipped" | "in_progress" | "planned";

export interface ShippedPipeline {
  name: string;
  pipeline: string;
  engine: string;
  scs: string;
  needs_ai: boolean;
  note: string;
}

export interface RoadmapItem {
  wcag: string;
  issue: string;
  ai_fit: string;
  model_class: string;
  what: string;
  status: TrackingStatus;
  reuse: string;
  note: string;
}

// Per-WCAG coverage breakdown, mirrors src/audit/coverage_matrix.py.
export type CoverageMethod = "automated" | "partial" | "ai-assisted" | "manual";

export interface CoverageCriterion {
  sc: string;
  name: string;
  level: "A" | "AA";
  method: CoverageMethod;
  pipelines: string[];
  confidence: string;
  automated_check: string;
  manual_check: string;
}

export interface CoverageData {
  total: number;
  by_method: Record<CoverageMethod, number>;
  covered: number;
  manual_only: number;
  methods: CoverageMethod[];
  method_labels: Record<CoverageMethod, string>;
  method_blurb: Record<CoverageMethod, string>;
  criteria: CoverageCriterion[];
}

export interface TrackingData {
  shipped: ShippedPipeline[];
  roadmap: RoadmapItem[];
  counts: { shipped: number; in_progress: number; planned: number };
  coverage: CoverageData;
}

// --- Coverage (/api/coverage/checks, /api/coverage/found) -------------
// Mirrors src/audit/web/coverage_checks.py and src/audit/web/issue_share.py.

/** How Axcess checks a criterion; "not_needed" is 4.1.1 Parsing in WCAG 2.1. */
export type CheckMethod = "automated" | "partial" | "ai-assisted" | "manual" | "not_needed";

/** The other checks a study row credits; "click_through" is axe-core after Click-Through. */
export type StudyCheck = "click_through" | "image" | "focus" | "keyboard" | "visual" | "semantic" | "responsive";

export interface StudyFigures {
  sc: string; // WCAG number, or "other"
  share: number; // of all problems, 0-1 (4.1.1 left out)
  rule_check: number; // of this criterion's problems, the share axe-core finds
  other_checks: number; // the share Axcess's other checks add (an estimate)
  checks: StudyCheck[];
}

export interface AxeRuleInfo {
  id: string;
  help: string;
  description: string;
  url: string;
}

export interface Guidance {
  title: string;
  url: string;
}

export interface CheckCriterion {
  sc: string;
  name: string;
  understanding_url: string;
  apg: Guidance[];
  level: string;
  principle: string;
  guideline: string;
  method: CheckMethod;
  checks: DetectionPipeline[];
  rules: AxeRuleInfo[];
  confidence: string;
  does: string;
  you: string;
  technical: string;
  study: StudyFigures | null;
}

export interface CommonProblem {
  label: string;
  share_of_sites: number;
  rule: string;
  sc: string;
}

export interface CoverageChecks {
  wcag_version: WcagVersion;
  scan_default_version: WcagVersion;
  axe_version: string;
  criteria: CheckCriterion[];
  study: StudyFigures[];
  study_source_url: string;
  other_checks_hit_rate: number;
  common_problems: CommonProblem[];
  common_source_url: string;
}

export type FoundLayer = "axe_loaded" | "axe_click_through" | "alfa" | "probes" | "image" | "semantic";

export interface CoverageScanOption {
  id: number;
  seed_url: string;
  finished_at: string | null;
}

export interface CoverageFound {
  scan_id: number | null;
  scans: CoverageScanOption[];
  scans_included: number;
  scans_completed: number;
  layers: {
    total: number;
    layers: { layer: FoundLayer; count: number; share: number | null }[];
    excluded_not_a_problem: number;
    excluded_records: number;
  };
  axe_rules: {
    rule_id: string;
    help: string;
    category: string;
    criteria: string[];
    loaded: number;
    click_through: number;
  }[];
  found_by_criterion: { sc: string; count: number }[];
  estimate: {
    available: boolean;
    axe_sample: number;
    min_sample: number;
    found: number;
    estimated_total: number | null;
    share: number | null;
    criteria: {
      sc: string;
      deque_share: number;
      axe_rate: number;
      axe_found: number;
      found: number;
      estimated_total: number;
      method: "axe_rate" | "issue_share";
    }[];
    source_title: string;
    source_url: string;
  };
  manual_review: {
    evaluations: number;
    failed: number;
    found: number;
    share: number | null;
    scans: { scan_id: number; seed_url: string; failed: number; found: number }[];
  };
}

// --- Expert evaluation workbench --------------------------------------

export type EvaluationStatus = "draft" | "in_progress" | "completed";
export type ManualOutcome =
  "not_started" | "pass" | "fail" | "not_tested" | "needs_follow_up";

export interface EvaluationRecord {
  id: number | null;
  scan_id: number;
  target_standard: string;
  target_level: "A" | "AA" | "AAA";
  purpose: string;
  scope_included: string;
  scope_excluded: string;
  sample_description: string;
  reviewer: string;
  methods_note: string;
  limitations: string;
  status: EvaluationStatus;
  created_at: string | null;
  updated_at: string | null;
  exists: boolean;
}

export interface ManualEvidence {
  id: number;
  manual_check_result_id: number;
  page_id: number | null;
  page_url?: string | null;
  evidence_url: string;
  note: string;
  created_at: string;
}

export interface ManualCheck {
  criterion: Omit<CoverageCriterion, "pipelines">;
  result_id: number | null;
  outcome: ManualOutcome;
  rationale: string;
  tested_at: string | null;
  updated_at: string | null;
  evidence: ManualEvidence[];
}

export interface ManualChecksResponse {
  evaluation: EvaluationRecord;
  checks: ManualCheck[];
}

/** How one visited page loaded (`pages_queries.load_result`). */
export type PageLoadResult = "loaded" | "error_status" | "not_loaded";

/** Sort keys `GET /api/scans/{id}/pages` accepts (`pages_queries.PageSort`). */
export type ScanPagesSort =
  | "load_desc"
  | "load_asc"
  | "url_asc"
  | "url_desc"
  | "occurrences_desc"
  | "occurrences_asc"
  | "images_desc"
  | "images_asc"
  | "states_desc"
  | "states_asc";

/** One page a report visited (`pages_queries.ScanPageRow`). */
export interface ScanPageRow {
  page_id: number;
  url: string;
  title: string | null;
  /** The HTTP status the server answered with; null when the fetch failed. */
  status_code: number | null;
  load_result: PageLoadResult;
  /** Why the page was not scanned; null when it was. Absent from servers
   *  before 2026-12-19. */
  reason?: PageReason | null;
  /** Whose bot check stopped it, when its page named the service. */
  bot_check?: BotCheckService | null;
  /** Every occurrence stored on this page, as its Page details lists them. */
  occurrence_count: number;
  /** Images found on this page, as its Page details lists them. */
  image_count: number;
  /** Page states opened by clicking on this page. */
  page_state_count: number;
}

/** `GET /api/scans/{id}/pages` (`pages_queries.ScanPagesResponse`). */
export interface ScanPagesResponse {
  scan_id: number;
  /** Every page the scan recorded, whatever the limit and offset. */
  total: number;
  /** Pages whose fetch failed, across the whole report. */
  not_loaded_count: number;
  /** Pages that answered with an error status (400 or above), across the report. */
  error_status_count: number;
  limit: number;
  offset: number;
  sort: ScanPagesSort;
  pages: ScanPageRow[];
}

/** A linked file's type (`linked_files.formats.FileType`). */
export type LinkedFileType =
  | "pdf"
  | "docx"
  | "doc"
  | "pptx"
  | "ppt"
  | "xlsx"
  | "xls"
  | "odt"
  | "odp"
  | "ods"
  | "rtf"
  | "google_doc"
  | "google_sheet"
  | "google_slides"
  | "google_drive";

/** The three statuses the Documents tab shows (`linked_files_queries.ShownStatus`). */
export type LinkedFileStatus = "mostly_sure" | "not_sure" | "could_not_check";

/** Why a file could not be checked (`linked_files.formats.Reason`). */
export type LinkedFileReason =
  | "type_not_checked_yet"
  | "old_format"
  | "google_file"
  | "broken_link"
  | "http_error"
  | "password"
  | "too_large"
  | "timed_out"
  | "not_a_pdf"
  | "damaged"
  | "robots"
  | "blocked"
  | "limit"
  | "not_checked";

/** A machine check a file can fail (`linked_files.formats.FailedCheck`). */
export type LinkedFileCheck =
  | "not_tagged"
  | "no_text"
  | "blocks_assistive_tech"
  | "field_no_name"
  | "link_no_description"
  | "no_alt_text"
  | "formula_no_description"
  | "table_cells_misplaced"
  | "table_uneven_rows"
  | "untagged_text"
  | "no_title"
  | "no_language"
  | "table_no_header"
  | "slide_no_title"
  | "no_headings"
  | "skipped_heading_level"
  | "unclear_link_text";

/** Which check read a file (`linked_files.formats.CheckedAs`): decided by its bytes. */
export type LinkedFileCheckedAs = "pdf" | "docx" | "pptx";

/** How a page reaches a file (`linked_files.formats.RefKind`). */
export type LinkedFileRefKind = "link" | "revealed_link" | "iframe" | "object" | "embed";

/** One place a page of the report reaches a file (`linked_files_queries.LinkedFileRef`). */
export interface LinkedFileRef {
  page_id: number;
  page_url: string;
  page_title: string | null;
  how: LinkedFileRefKind;
  /** The link's accessible name, or the frame's or embed's title. */
  link_text: string;
  /** The control a reader presses before the link exists, if any. */
  revealed_by: string | null;
}

/** One file in the Documents tab (`linked_files_queries.LinkedFileRow`). */
export interface LinkedFileRow {
  file_id: number;
  url: string;
  /** Its file name, else the first link's text. */
  name: string;
  file_type: LinkedFileType;
  off_site: boolean;
  status: LinkedFileStatus;
  reason: LinkedFileReason | null;
  /** Failed checks that prove a problem: what makes the file "Mostly sure". */
  failed_checks: LinkedFileCheck[];
  /** Failed checks that do not prove a barrier on their own (Word and
   *  PowerPoint only); they never make a file "Mostly sure". */
  possible_problems?: LinkedFileCheck[];
  /** Which check read the file; null when none did. A Google Doc is "docx". */
  checked_as?: LinkedFileCheckedAs | null;
  /**
   * Every check that ran on the file, in report order. A PDF lists only the
   * structure checks that applied to it; one checked before 2026-11-18 ran
   * the first five.
   */
  checks_run?: LinkedFileCheck[];
  http_status: number | null;
  is_form: boolean | null;
  page_count: number | null;
  /** Distinct pages of the report that reach the file; the pages are on its own page. */
  referring_page_count: number;
  /** The first file at another address with the same bytes, whose result
   *  this one shares; null when it has no earlier copy. */
  same_as?: { file_id: number; name: string } | null;
  /** A picture of the first page is stored (PDFs the check could read). */
  has_thumbnail?: boolean;
  /** When the file says it was created and last changed (ISO 8601), from its
   *  own properties; null when it does not say, was not read, or was checked
   *  before 2026-11-25. Not when it was posted. */
  created_at?: string | null;
  modified_at?: string | null;
}

/** One way a page reaches a file (`linked_files_queries.DocumentRefWay`). */
export interface DocumentRefWay {
  how: LinkedFileRefKind;
  link_text: string;
  revealed_by: string | null;
}

/** One page a file appears on, and every way it does (`linked_files_queries.DocumentPage`). */
export interface DocumentPage {
  page_id: number;
  page_url: string;
  page_title: string | null;
  ways: DocumentRefWay[];
}

/** `GET /api/scans/{id}/documents/{file}` (`linked_files_queries.ScanDocumentResponse`). */
export interface ScanDocumentResponse {
  scan_id: number;
  file: LinkedFileRow;
  /** At most 2,000, in address order; `file.referring_page_count` is the total. */
  pages: DocumentPage[];
}

/**
 * `GET /api/scans/{id}/documents/{file}/pages/{page}`
 * (`linked_files_queries.DocumentOnPage`): where one file is linked on one
 * page, for the inspector to mark.
 */
export interface DocumentOnPage {
  file_id: number;
  page_id: number;
  name: string;
  refs: LinkedFileRef[];
  /** False when the scan kept no copy of the page. */
  saved_copy: boolean;
  /** Each element of the saved copy that reaches the file, in page order. */
  places: ElementPlace[];
}

/** How many of one page's links to a file its saved copy hides (`linked_files_queries.PageHiddenLinksModel`). */
export interface PageHiddenLinks {
  page_id: number;
  /** Links to the file in the page's saved copy (the inspector's count). */
  links: number;
  /** How many are hidden when the page loads; null when the page was not checked. */
  hidden: number | null;
  /** How many of the hidden ones a screen reader can still read. */
  screen_reader: number | null;
  /** Why they are hidden, each cause once (``audit/rules/hidden_at_load.js``). */
  causes: HiddenCause[];
}

/**
 * `GET /api/scans/{id}/documents/{file}/hidden-links?page=…`
 * (`linked_files_queries.DocumentHiddenLinksResponse`): only pages of the
 * report that reach the file are answered.
 */
export interface DocumentHiddenLinksResponse {
  scan_id: number;
  file_id: number;
  pages: PageHiddenLinks[];
}

/** A saved page state, and the links to the file a click shows in it (`linked_files_queries.StateLinksModel`). */
export interface StateLinks {
  state_key: string;
  /** Each link the page hid when it loaded and this state shows, in this state's saved copy. */
  places: ElementPlace[];
}

/**
 * `GET /api/scans/{id}/documents/{file}/pages/{page}/states`
 * (`linked_files_queries.DocumentLinkStates`): which saved page states show
 * links to the file that the page hid when it loaded.
 */
export interface DocumentLinkStates {
  file_id: number;
  page_id: number;
  /** False when page load could not be checked: offer every state, as before. */
  checked: boolean;
  /** Only the states that show at least one such link, in the scan's order. */
  states: StateLinks[];
  /** Links hidden at page load that no saved page state shows. */
  never_shown: number;
  /** Saved page states that could not be checked. */
  unchecked_states: number;
}

/** `GET /api/scans/{id}/documents` (`linked_files_queries.ScanDocumentsResponse`). */
export interface ScanDocumentsResponse {
  scan_id: number;
  /** False when the scan did not look for documents at all. */
  recorded: boolean;
  total: number;
  counts: Record<LinkedFileStatus, number>;
  limit: number;
  offset: number;
  files: LinkedFileRow[];
}

/** What a person answered to "Is this a real problem?" about an occurrence:
 *  "report" confirms it, "repeat" is the same as one already confirmed, and
 *  "not_a_problem" is also its status "Not a problem": each sets the other.
 *  Null means not checked yet. */
export type ReviewDecision = "report" | "repeat" | "not_a_problem";
/** What a review says. */
export interface ReviewState {
  decision: ReviewDecision | null;
  /** What a person calls a confirmed problem; "" when nobody has. */
  title: string;
  /** For a repeat: the review of the confirmed problem it is the same as.
   *  Null when nobody said which. */
  repeat_of: number | null;
  /** Issue notes, as stored: trimmed, with email addresses, phone numbers
   *  and sign-in tokens removed. */
  notes: string;
}
/** A person's review of one occurrence, made in the page inspector. */
export interface OccurrenceReview extends ReviewState {
  id: number;
  updated_at: string;
}
/** An occurrence, by its ID: one of the two, the other is null. */
export interface OccurrenceId {
  a11y_finding_id: number | null;
  page_image_id: number | null;
}
/** What a review said before or after a save. Its notes are null when the save left
 *  them alone: one answer can change thousands of reviews. */
type SavedState = Omit<ReviewState, "notes"> & { notes: string | null };
/** What one save did to one occurrence's review, on this page or another. */
export interface ReviewChange extends OccurrenceId {
  review_id: number;
  page_id: number;
  before: SavedState;
  after: SavedState;
  /** Which answer it has after the save. An undo takes back this one only, and
   *  not a newer one that says the same. */
  answer_id: string;
  /** For one that was "not a problem", which is a status too: the last change
   *  of its status, after the save. An undo sets that status again only if
   *  nothing has changed it since. */
  status_change_id: number | null;
}
/** What an undo sends for each of them (`occurrence_reviews.ToPutBack`): no more
 *  than it needs, because one answer can change thousands. */
export interface ReviewToPutBack
  extends Pick<ReviewChange, "review_id" | "answer_id" | "status_change_id">,
    Pick<ReviewState, "decision" | "repeat_of"> {
  /** Null leaves the notes as they are. */
  notes: string | null;
}
/** Repeats of a problem that a save took back, and what they say now. */
export interface MovedRepeats {
  decision: ReviewDecision | null;
  /** The problem they repeat now. Null for those back to check, and for a
   *  repeat of no problem in particular. */
  repeat_of: number | null;
  /** How many elements: one with two results counts once. */
  elements: number;
}
/** One more element that a "yes" includes, by the occurrences on it. */
export type ElementToInclude = Pick<OccurrenceReviewRequest, "a11y_finding_ids" | "page_image_ids">;
/** ``PUT /api/scans/{id}/pages/{page}/review``: every occurrence on one element. */
export interface OccurrenceReviewRequest {
  a11y_finding_ids: number[];
  page_image_ids: number[];
  /** Left out, each occurrence keeps its answer. */
  decision?: ReviewDecision | null;
  /** Left out or null, each occurrence keeps its notes. */
  notes?: string | null;
  /** What to call a confirmed problem. "" goes back to the element's own words. */
  title?: string;
  /** With "repeat": the confirmed problem it is the same as, by every review on
   *  its element. Each occurrence then repeats the one of its own kind. */
  repeat_of?: number[] | null;
  /** Others on the page that a "yes" includes as repeats, with at most 500 occurrences.
   *  One that has an answer by now, to any of its occurrences, is left as it is. */
  repeat_elements?: ElementToInclude[];
}
/** What a save did in the report, or an undo of one
 *  (``POST /api/scans/{id}/reviews/undo``). */
export interface ReviewsSaved {
  /** Every review it changed, on this page or another. */
  changed: ReviewChange[];
  /** Those it left alone, because of an answer given in the meantime. */
  kept: (OccurrenceReview & OccurrenceId)[];
  /** Each occurrence that a save named, as it is stored now. One that said this
   *  already, from another window, is not among the changed ones. */
  named?: (OccurrenceReview & OccurrenceId)[];
}
/** ``GET /api/scans/{id}/pages/{page}/reviews``: each one on the page, as it is stored now. */
export interface PageReviews {
  reviews: (OccurrenceReview & OccurrenceId)[];
}
/** ``GET /api/scans/{id}/confirmed-problems``: what a person confirmed so far for one issue
 *  type, on every page: what others can be a repeat of. At most 500, those of the page that
 *  asks and those it repeats first (``likeliest_first`` in ``src/audit/repeat_groups.py``). */
export interface ConfirmedProblems {
  confirmed: ConfirmedProblem[];
  /** How many there are, with those left out. */
  total_confirmed: number;
}
/** The review as stored, and what else the save did. */
export type SavedOccurrenceReview = OccurrenceReview & Required<ReviewsSaved> & { moved: MovedRepeats[] };

/** What an occurrence is, for finding others of its kind and for naming it. */
export interface OccurrenceFacts {
  /** Its issue type; null for an image the scan found nothing wrong with. */
  issue_key: string | null;
  /** The same for two occurrences of one kind, such as text in the same two colors. */
  kind: string;
  /** The two colors, when the problem is their contrast. */
  colors: MeasuredColors | null;
  /** What the element says, or what it is when it says nothing. */
  words: string;
  /** The check could not tell if it is a problem, so the same kind says little. */
  cant_tell: boolean;
}

export interface PageEvidence {
  page: {
    id: number;
    scan_id: number;
    url_normalized: string;
    title: string | null;
    status_code: number | null;
    render_mode: string;
    fetched_at: string | null;
  };
  a11y_findings: Array<OccurrenceFacts & {
    id: number;
    /** A fix suggestion can be asked for: false for an issue marked "for
     *  information", which the suggestion service refuses. */
    can_suggest: boolean;
    pipeline: string;
    rule_id: string;
    criterion_sc: string | null;
    wcag_sc: string | null;
    wcag_level: string | null;
    impact: string | null;
    help: string;
    target_selector: string;
    failure_summary: string | null;
    html_snippet: string | null;
    status: FindingStatus;
    screenshot_hash: string | null;
    /** The form error check's picture from before the form's button was
     *  pressed, beside `screenshot_hash` from after it. */
    before_screenshot_hash: string | null;
    /** The screenshot was taken with keyboard focus on the element (Focus
     *  Visible, in reports made since 2026-11-25), so the caption says so. */
    screenshot_focused: boolean;
    engine_outcome: "failed" | "cant_tell";
    engine_evidence_json: string | null;
    target_display?: string;
    engine_evidence_status?: "complete" | "truncated" | "recovered" | "unavailable";
    manual_review_hint?: string | null;
    /** The control operated before this markup existed; null when the
     *  finding was present at page load. */
    revealed_by: string | null;
    /** Every control to operate, in order, ending with `revealed_by`; null at
     *  page load, and when the scan did not save them. */
    click_path: string[] | null;
    /** Which captured DOM state shows this finding, matching
     *  `PageDomState.state_key`. Null for load-state findings and for reports
     *  made before state capture. The label above cannot stand in for it:
     *  several controls on a page can share an accessible name. */
    revealed_state_key: string | null;
    /** For an AI review finding, the element it is about, named the way a
     *  browser can count it (the 3rd of 12 `a`). Null when not worked out. */
    element_place: ElementPlace | null;
    /** A person's review of this occurrence; null until one is saved. */
    review: OccurrenceReview | null;
  }>;
  image_occurrences: Array<OccurrenceFacts & {
    occurrence_id: number;
    alt_text: string | null;
    context_snippet: string | null;
    position: number;
    above_fold: boolean;
    content_hash: string;
    src_url_canonical: string;
    mime: string | null;
    ocr_text: string | null;
    vlm_classification: Classification | null;
    vlm_rationale: string | null;
    /** A fix suggestion can be asked for: an image in an issue that is not
     *  marked "for information" (an alt text that already matches is not). */
    can_suggest: boolean;
    /** Which element of the saved copy the image came from; null when the
     *  page kept no copy or the copy disagrees with the stored occurrence. */
    locator: ImageLocator | null;
    /** In a <noscript> or <template> element, which the saved copy on
     *  screen does not show (usually a lazy-loaded image's backup copy). */
    hidden_in_copy: boolean;
    /** A person's review of this image on this page; null until one is saved. */
    review: OccurrenceReview | null;
  }>;
}

/** The `index`th of the `total` elements `selector` matches in the saved copy. */
export interface ElementPlace {
  selector: string;
  index: number;
  total: number;
}

/**
 * The `index`th of the `total` elements of `kind` in the saved copy's body.
 * `candidate` is the image address as its attribute wrote it; `text` is an
 * inline SVG's drawn text. Both are checked before it is outlined.
 */
export interface ImageLocator {
  kind: "img" | "source" | "svg";
  index: number;
  total: number;
  candidate: string | null;
  text: string | null;
}

// ---------------------------------------------------------------
// Page / DOM inspector (served by /api/scans/{id}/pages/{page}/inspect).
// Serves the rendered document captured at scan time when the scan stored it;
// otherwise a live re-render of one recorded page. The issue highlight is
// applied client-side as a CSS outline. Never a legal/conformance verdict,
// just evidence that the page still shows what the scan saw.
// ---------------------------------------------------------------

export interface PageInspection {
  page: {
    id: number;
    url: string;
    title: string | null;
    /** Status captured at scan time (the re-render status is on `render`). */
    status_code: number | null;
    render_mode: string;
    captured_at: string | null;
    /** Whether the page as it loaded was saved. Without it, asking for that
     *  page state loads the live site. */
    saved_copy: boolean;
  };
  /**
   * Whether the scan was configured to persist rendered pages. When false
   * the render source is always "live" (on-demand re-render), and the UI
   * says so instead of implying a missing capture.
   */
  store_rendered_html: boolean;
  /**
   * DOM states the interaction probe captured for this page, in the order it
   * reached them. Metadata only — ask for one by `state_key` to get its
   * markup, because the documents are large and a reviewer reads one at a
   * time. Empty for pages where no click revealed a new finding, and for
   * reports made before state capture.
   */
  states: PageDomState[];
  /**
   * The CSS the scan saved with the copy of the page as it loaded, or null
   * (older reports, scans that kept no copies, and every live render).
   */
  saved_styles: SavedStyles | null;
  render: {
    ok: boolean;
    /**
     * "stored" = the page as it loaded, persisted at scan time;
     * "live" = re-rendered now; "state" = markup captured after a control was
     * operated.
     */
    source?: "stored" | "live" | "state";
    /** Present when `ok` is false, why this document could not be served. */
    error?: string;
    /** Echoed back when a specific state was requested, found or not. */
    state_key?: string;
    final_url?: string;
    status_code?: number;
    dom_html?: string;
    dom_chars?: number;
    dom_truncated?: boolean;
    /**
     * The documents of the page's frames, saved with the page as it loaded.
     * Only on "stored"; empty for reports made before frames were saved.
     */
    frames?: SavedFrame[];
  };
}

/**
 * One frame's document, saved with the page. Untrusted scanned content, like
 * the page itself.
 */
export interface SavedFrame {
  /** 1-based, unique within the page. */
  frame_id: number;
  /** 0 when the frame is in the page itself, else the `frame_id` it is inside. */
  parent_id: number;
  /** Which `<iframe>` or `<frame>` it is in its parent document, from 0, in
   *  document order, not counting any inside `<noscript>`. */
  index: number;
  /** The frame's own address; about:blank for one the page's code filled. */
  url: string;
  html: string;
}

export interface PageDomState {
  /** Identifies the control's DOM location, not just its name: several
   *  controls on a page can share an accessible name. */
  state_key: string;
  /** Accessible name of the control that was operated, for display. */
  revealed_by: string;
  /** Controls operated to arrive here, ending with this state's own. The
   *  reproduction recipe for a reviewer working by hand. */
  path_labels: string[];
  /** The CSS the scan saved with this state's copy, or null. */
  saved_styles: SavedStyles | null;
}

/**
 * A saved copy's CSS, read from the live page during the scan and served by
 * /api/scans/{id}/pages/{page}/saved-styles.css from the review UI's origin.
 */
export interface SavedStyles {
  /** Root-relative URL of the stylesheet, versioned by its content. */
  url: string;
  /** False when the scan hit a size limit or could not read a sheet. */
  complete: boolean;
  /** Computed styles of a few elements, taken with the CSS. */
  fingerprint: StyleFingerprint;
}

/** One sampled element's computed styles at scan time. */
export interface StyleSample {
  /** Position in the filtered element order (see lib/styleFingerprint.ts). */
  index: number;
  fontFamily: string;
  fontWeight: string;
  color: string;
  backgroundColor: string;
  textDecorationLine: string;
}

export interface StyleFingerprint {
  /** The colour scheme the scan's browser preferred. */
  scheme?: "light" | "dark";
  forced_colors?: boolean;
  samples?: StyleSample[];
}


export type ComparisonCategory = "new" | "still_detected" | "changed" | "no_longer_detected" | "cannot_compare";
/** Where a group was found: only in the later report, only in the earlier one, or both. */
export type ComparisonChange = "new" | "resolved" | "remaining";
export interface ComparisonLink { label: string; url: string }
export interface ComparisonSnapshot {
  /** Every stored finding, cross-page repeats included (what location matching compares). */
  occurrences: number;
  /** The group as the Issues table counts it, each element once. */
  issue_occurrences: number;
  pages: number;
  statuses: Record<string, number>;
  outcomes: Record<string, number>;
  issues: ComparisonLink[];
  evidence: ComparisonLink[];
}
export interface ComparisonRow {
  key: string;
  pipeline: string;
  title: string;
  category: ComparisonCategory;
  change: ComparisonChange;
  wcag_sc: string | null;
  wcag_name: string | null;
  conformance: ConformanceLabel;
  before: ComparisonSnapshot | null;
  after: ComparisonSnapshot | null;
  limitations: string[];
}
export interface ComparisonNote {
  text: string;
  /** The scans it is true of, earlier first; empty when it is about the pair. */
  scans: number[];
  /** True of one scan or the pair, so it can make a group look new or resolved. */
  differs: boolean;
}
export interface ComparisonCoverageState {
  state: "complete" | "incomplete" | "unknown" | "disabled";
  checked: number | null;
  total: number;
}
export interface ComparisonReport {
  coverage: Array<{ pipeline: string; before: ComparisonCoverageState; after: ComparisonCoverageState }>;
  current: { id: number; seed_url: string; started_at: string };
  baseline: { id: number; seed_url: string; started_at: string } | null;
  counts: Record<ComparisonCategory, number>;
  changes: Record<ComparisonChange, number>;
  before_totals: ComparisonTotals | null;
  after_totals: ComparisonTotals;
  pipeline_counts: Record<string, number>;
  /** Names, never values, of the detection settings that differ. */
  settings_changed: string[];
  limitations: string[];
  /** Each coverage note once, without those the coverage table states. */
  notes: ComparisonNote[];
  rows: ComparisonRow[];
  total: number;
  page: number;
  page_size: number;
}
/** Issue groups and occurrences, counted as the Issues table counts them. */
export interface ComparisonTotals { groups: number; occurrences: number }
export interface SiteHistoryPoint extends ComparisonTotals {
  id: number;
  started_at: string;
  finished_at: string | null;
}
/** Completed public reports of one site, oldest first. */
export interface SiteHistory {
  site_url: string;
  /** Every completed report of the site; ``scans`` keeps the most recent. */
  total: number;
  scans: SiteHistoryPoint[];
}

/** A file the report's Export panel offers (``export_options.PANEL_FORMATS``). */
/** The Export panel's files: ``xlsx`` is the LSA audit report and ``its`` the
 *  U-M ITS technical review. The route serves more formats than the panel. */
export type ExportFormat = "xlsx" | "its";
export interface ExportFormatOption {
  format: ExportFormat;
  /** The downloaded file's name, ``_DRAFT`` and ``_REDACTED`` markers included. */
  filename: string;
  /** Bytes of the file as the download route renders it now. */
  size_bytes: number;
}
/** ``GET /api/scans/{id}/exports``: what each download will deliver. */
export interface ExportOptions {
  scan_id: number;
  /** Every file downloads as a labeled draft: expert review is unfinished. */
  draft: boolean;
  evaluation_status: string;
  /** The files described are redacted copies: likely private details are
   *  replaced with "[redacted]". Names and sizes are for those copies. */
  redacted: boolean;
  formats: ExportFormatOption[];
}

// ---------------------------------------------------------------------------
// Report Images tab (GET /api/scans/:id/images, src/audit/web/image_inventory.py)
// ---------------------------------------------------------------------------

/** A question asked of the report's images. An image is in one or two groups. */
export type ImageGroup = "with_text" | "missing_alt" | "with_alt";

/** One verdict on an image's alt text, worst first. */
export type AltVerdict = "needs_alt" | "needs_better" | "not_checked" | "good";

/** What decided the verdict: the page code, the text match, or the local model. */
export type AltVerdictSource = "page_code" | "text_match" | "local_model";

export interface ImageGroupCounts {
  total: number;
  good: number;
  needs_better: number;
  needs_alt: number;
  not_checked: number;
}

export interface ReportImage {
  image_id: number;
  content_hash: string;
  mime: string | null;
  image_url: string;
  has_svg_text: boolean;
  groups: ImageGroup[];
  page_count: number;
  sample_page_id: number | null;
  sample_page_url: string | null;
  /** null: no alt attribute. "": alt="" (marked decorative). */
  alt_text: string | null;
  alt_text_variants: number;
  has_text: boolean;
  image_text: string | null;
  verdict: AltVerdict;
  verdict_source: AltVerdictSource | null;
  verdict_reason: string;
  suggestion: string | null;
  suggestion_model: string | null;
  can_check: boolean;
  finding_id: number | null;
}

/** One page an image appears on (`ImagePage` in image_inventory.py). */
export interface ImagePage {
  page_id: number;
  page_url: string;
  page_title: string | null;
  /** Each place's alt text on this page, once each: null is no alt attribute, "" is alt="". */
  alt_texts: Array<string | null>;
}

/** One image and the pages it appears on, from `GET /api/scans/{id}/images/{imageId}`. */
export interface ReportImageDetail {
  image: ReportImage;
  /** Up to 2,000 pages; `image.page_count` says how many there are. */
  pages: ImagePage[];
  check_available: boolean;
}

export interface ReportImagesResponse {
  scan_id: number;
  group: ImageGroup;
  verdict: AltVerdict | null;
  q: string;
  counts: Record<ImageGroup, ImageGroupCounts>;
  total: number;
  limit: number;
  offset: number;
  rows: ReportImage[];
  /** Whether a local model is set up to check alt text. */
  check_available: boolean;
}

// ---------------------------------------------------------------------------
// "Suggest alt text for all images" (GET and POST
// /api/scans/:id/images/alt-check-all, src/audit/web/alt_check_all.py)
// ---------------------------------------------------------------------------

/** Whether a run is working for this report: "waiting" is working, but held while a scan runs. */
export type AltCheckAllState = "idle" | "running" | "waiting" | "ended";

/** How a run ended. "model_stopped": the model could not answer three images in a row. */
export type AltCheckAllEndReason = "finished" | "stopped" | "model_stopped" | "report_gone" | "error";

/** Why a run cannot start now. "busy": another report's run has the model. */
export type AltCheckAllBlocked =
  | "check_off"
  | "protected"
  | "not_a_report"
  | "service_stopped"
  | "busy"
  | "nothing_left";

/** `AltCheckAllStatus` in alt_check_all.py. */
export interface AltCheckAllStatus {
  scan_id: number;
  state: AltCheckAllState;
  end_reason: AltCheckAllEndReason | null;
  can_start: boolean;
  blocked: AltCheckAllBlocked | null;
  /** The report whose run has the model, when it is another report. */
  busy_scan_id: number | null;
  /** Images with no suggestion that the model can look at: what a run would cover now. */
  remaining: number;
  /** Images with no suggestion that the model cannot look at; a run leaves them out. */
  left_out: number;
  /** This run, or the last one for this report since Axcess started. */
  total: number;
  written: number;
  failed: number;
  /** The image the model is looking at now. */
  current_image_id: number | null;
  /** From this run's own speed; null until three images are timed. */
  seconds_left: number | null;
  /** The images this run could not answer (the first 200). */
  failed_image_ids: number[];
}

export interface ReportImagesFilter {
  group: ImageGroup;
  verdict: AltVerdict | "";
  q: string;
  limit: number;
  offset: number;
}

/* ---------------------------------------------------------------------------
 * AI fix suggestions (src/audit/suggest/models.py). Mirrors the Pydantic
 * models; keep the two in step.
 * ------------------------------------------------------------------------- */

export type SuggestionOccurrenceKind = "a11y" | "image";
export type SuggestionStatus = "queued" | "running" | "ready" | "failed" | "cancelled";
export type SuggestionAudience = "developer" | "editor";
export type SuggestionCheckOutcome = "passed" | "still_fails" | "not_checked";
export type SuggestionConfidence = "likely" | "guess";
export type SuggestionFeedback = "helpful" | "not_helpful";
export type SuggestionErrorCode =
  | "model_unavailable"
  | "model_missing"
  | "model_not_local"
  | "timeout"
  | "bad_answer"
  | "no_change"
  | "restarted"
  | "occurrence_gone"
  | "internal";
/**
 * Which AI service help text should name: "private" is the desktop app's
 * own sandboxed service (Settings > AI features); "ollama" an Ollama the
 * person runs; "llama_cpp" a llama.cpp server an administrator set up.
 */
export type AiService = "private" | "ollama" | "llama_cpp";

export type SuggestionAvailabilityReason =
  | "ready"
  | "turned_off"
  | "database_update_needed"
  | "model_unavailable"
  | "model_missing";

export interface SuggestionCodeOption {
  kind: "minimal" | "matches_pattern";
  label: string;
  after_html: string;
  css: string | null;
  check_outcome: SuggestionCheckOutcome;
}

export interface SuggestionResult {
  version?: 1 | 2;
  summary: string;
  developer:
    | { explanation: string; after_html: string | null; css: string | null }
    | { change_sentence: string; options: SuggestionCodeOption[] };
  editor: {
    steps: string[];
    paste_text: Array<{ label: string; value: string }>;
    needs_developer: boolean;
  };
  /** From the scan's stored evidence, never from the model. */
  before_html: string | null;
  confidence: SuggestionConfidence;
  needs_manual_check: boolean;
  manual_check_reason: string | null;
  check_rule_id: string | null;
  /** Saved rule guidance, never a model-generated link. */
  help_url?: string | null;
}

export interface SuggestionRecord {
  id: number;
  scan_id: number;
  page_id: number;
  occurrence_kind: SuggestionOccurrenceKind;
  occurrence_id: number;
  status: SuggestionStatus;
  audience_default: SuggestionAudience;
  text_model: string;
  vision_model: string | null;
  result: SuggestionResult | null;
  check_outcome: SuggestionCheckOutcome | null;
  error_code: SuggestionErrorCode | null;
  error_detail: string | null;
  feedback: SuggestionFeedback | null;
  created_at: string;
  finished_at: string | null;
  /** 1 = next to run. Null once it is no longer waiting. */
  queue_position: number | null;
}

export interface SuggestionAvailability {
  enabled: boolean;
  reason: SuggestionAvailabilityReason;
  service: AiService;
  text_model: string;
  vision_model: string;
  missing_models: string[];
  queue_length: number;
  scan_running: boolean;
}

/** Desktop AI setup (`/api/ai/*`). Only the desktop app serves these. */
export type AiTierId = "small" | "standard" | "large" | "extra_large";
export type AiInstallState = "idle" | "running" | "paused" | "failed" | "done";
export type AiInstallStep = "program" | "starting" | "model" | "text_model" | "vision_model" | "finishing";

export interface AiModelInfo {
  tag: string;
  size_bytes: number;
  licence: string;
}

export interface AiTierPlan {
  id: AiTierId;
  label: string;
  min_memory_gb: number;
  text: AiModelInfo;
  vision: AiModelInfo;
  models_bytes: number;
  download_bytes: number;
  fits: boolean;
  /** 8 GB of memory or less and a size for 16 GB or more: cannot be downloaded or started. */
  refused: boolean;
  /** The AI program and both models are on this computer and checked. */
  installed: boolean;
}

export interface AiInstallStatus {
  state: AiInstallState;
  tier: AiTierId | null;
  step: AiInstallStep | null;
  step_done_bytes: number;
  step_total_bytes: number;
  done_bytes: number;
  total_bytes: number;
  error: string | null;
}

export interface AiSetup {
  source: "system" | "private";
  base_url: string;
  /** "llama_cpp" for the private service; "ollama" for a setup saved before it. */
  backend: "ollama" | "llama_cpp";
  socket_path: string | null;
  /** "custom": your own model, not one of the sizes. */
  tier: AiTierId | "custom";
  text_model: string;
  /** Empty for your own model without an image add-on (text only). */
  vision_model: string;
  custom_model: {
    tag: string;
    size: number;
    gguf: { sha256: string };
    mmproj: { sha256: string } | null;
  } | null;
  ollama_version: string | null;
  llama_cpp_version: string | null;
}

export interface AiPlan {
  preferences: AiPreferences;
  hardware: {
    memory_bytes: number;
    /** Memory as computers are sold (16, not 15.3); 0 when unknown. */
    memory_gb: number;
    /** Memory on separate graphics cards, as sold; 0 for none or not known. */
    gpu_memory_gb: number;
    /** What the sizes are measured against: memory_gb plus gpu_memory_gb. */
    ai_memory_gb: number;
    free_disk_bytes: number;
    /** "other": a separate graphics card not recognised as NVIDIA or AMD. */
    accelerator: "apple" | "nvidia" | "amd" | "other" | "none";
  };
  program: {
    version: string;
    licence: string;
    release_url: string;
    download_bytes: number;
    available_for_this_computer: boolean;
    /** True when the desktop app includes the program: setup downloads only models. */
    included: boolean;
    /** A graphics build exists for this computer. */
    gpu_build: boolean;
  };
  tiers: AiTierPlan[];
  recommended: AiTierId | null;
  current: AiSetup | null;
  install: AiInstallStatus;
  /** Files copied in for "Use your own model", newest first. */
  my_models: MyModelFile[];
}

/** One GGUF file copied into the AI folder (``audit.ai.custom.MyModelFile``). */
export interface MyModelFile {
  sha256: string;
  file: string;
  size: number;
  kind: "model" | "image_addon";
  /** The model's own name from the file, or the file name. */
  name: string;
  /** An image add-on: the model it was copied with. */
  for_model: string | null;
}

export interface AiPreferences {
  enabled: boolean;
  choice_recorded: boolean;
  /** "Run AI on the graphics card only". */
  gpu_only: boolean;
}

/** Private desktop AI service. No download happens when it is started. */
export type AiRuntimeStartState = "started" | "already_running" | "model_missing" | "not_isolated" | "system_ollama_not_managed" | "ai_off" | "not_desktop" | "busy";
export interface AiRuntimeStartResponse {
  state: AiRuntimeStartState;
  isolated: boolean;
  reason: string | null;
  download_bytes: number | null;
  tier: AiTierId | null;
}
export interface AiRuntimeStatus {
  running: boolean;
  isolated: boolean;
  reason: string | null;
  /** A start is loading the models (at launch it runs in the background). */
  starting: boolean;
  /** While running: the service started with little free memory. */
  memory_warning?: string | null;
}
