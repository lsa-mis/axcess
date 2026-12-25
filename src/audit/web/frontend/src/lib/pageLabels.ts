import type { BotCheckService, PageLoadResult, PageReason } from "../api/types";

/** Plain-language labels for crawler implementation values shown to auditors. */
export function httpStatusLabel(status: number | null): string {
  if (status == null) return "Load result not recorded";
  if (status >= 200 && status < 300) return `Loaded successfully (HTTP ${status})`;
  if (status >= 300 && status < 400) return `Sent to another address (redirect, HTTP ${status})`;
  if (status === 401) return "Sign-in required (HTTP 401)";
  if (status === 403) return "Access blocked (HTTP 403)";
  if (status === 404) return "Page not found (HTTP 404)";
  if (status >= 400 && status < 500) return `Page could not be loaded (HTTP ${status})`;
  if (status >= 500) return `The website’s server had an error (HTTP ${status})`;
  return `Server response code ${status} (HTTP)`;
}

export function renderModeLabel(mode: string): string {
  if (mode === "js") return "Opened in a real browser";
  if (mode === "static") return "Page code read without a browser (fast scan)";
  return mode ? `How it was loaded: ${mode}` : "How it was loaded is not recorded";
}

/**
 * The service a bot check names, for people: the plain name, with the
 * product's own initials in brackets where they are not a word (WCAG SC
 * 3.1.4 Abbreviations, Level AAA). "other" names none: its page used words
 * more than one service uses. Mirrored in exports/pages_csv.py.
 */
export const BOT_CHECK_NAMES: Record<BotCheckService, string | null> = {
  cloudflare: "Cloudflare",
  aws_waf: "Amazon’s firewall (AWS WAF)",
  datadome: "DataDome",
  other: null,
};

/**
 * How one visited page loaded, and why it was not scanned, for the Pages
 * visited list.
 *
 * `not_loaded` is a page whose fetch failed: the crawler stores no status
 * for it (orchestrator `_record_page` with no result), so it reads "Could
 * not be loaded", the words the report summary uses for the same pages
 * ("3 pages could not be loaded"). Any other page shows the server's answer,
 * in the words Page details uses for it.
 *
 * Since 2026-12-19 (the developer's request: "on page could not scan we
 * also list a reason") the reason comes first where the code alone cannot
 * say it (`load_problems.page_reason`): a bot check, with the service when
 * its page named it; a redirect to a sign-in page, which answered 200; no
 * answer in time, or no connection. And "too many requests" (HTTP 429)
 * says what the site asked, which "Page could not be loaded (HTTP 429)"
 * did not. The code stays in brackets for a developer (docs/plain-language.md
 * rule 3). Mirrored in exports/pages_csv.py (`load_result_label`) for the
 * download; keep the two in step.
 */
export function pageLoadLabel(
  loadResult: PageLoadResult,
  status: number | null,
  reason?: PageReason | null,
  botCheck?: BotCheckService | null,
): string {
  if (reason === "bot_check") {
    const parts = [botCheck ? BOT_CHECK_NAMES[botCheck] : null, status == null ? null : `HTTP ${status}`].filter(
      Boolean,
    );
    return parts.length > 0 ? `Blocked by a bot check (${parts.join(", ")})` : "Blocked by a bot check";
  }
  if (reason === "sign_in" && status !== 401) return "Sent to a sign-in page";
  if (reason === "timed_out") return "Could not be loaded: the site did not answer in time";
  if (reason === "connection_failed") return "Could not be loaded: Axcess could not connect to the page";
  if (reason === "too_many_requests") return `The site asked Axcess to slow down (too many requests, HTTP ${status})`;
  if (loadResult === "not_loaded") return "Could not be loaded";
  return httpStatusLabel(status);
}

/**
 * Why pages were not scanned, after a count ("12 pages" + this), for the
 * Continue scan dialog: one phrase per reason, worded to read the same
 * after "1 page" and "12 pages". The same reasons as `pageLoadLabel`, in
 * the same words where they can be.
 */
export function notScannedPhrase(reason: PageReason, botCheck: BotCheckService | null): string {
  switch (reason) {
    case "bot_check": {
      const name = botCheck ? BOT_CHECK_NAMES[botCheck] : null;
      return name ? `blocked by a bot check (${name})` : "blocked by a bot check";
    }
    case "sign_in":
      return "behind a sign-in";
    case "timed_out":
      return "where the site did not answer in time";
    case "connection_failed":
      return "Axcess could not connect to";
    case "not_loaded":
      return "that could not be loaded";
    case "too_many_requests":
      return "where the site asked Axcess to slow down (too many requests, HTTP 429)";
    case "server_error":
      return "where the website’s server had an error (HTTP 500 or above)";
    case "not_found":
      return "not found (HTTP 404 or 410)";
    case "access_refused":
      return "where access was blocked (HTTP 403)";
    case "error_status":
      return "that answered with another error (HTTP 400 or above)";
  }
}
