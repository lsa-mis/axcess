# Continue scan: the pages and documents a report missed

Branch `continue-missed-work`, from `ui-overhaul` (the developer's request,
2026-12-18). Design agreed in chat the same day.

## What it does

A report can miss pages and documents: pages over its page limit, pages not
reached before it was stopped or Axcess closed, pages beyond its link depth,
and documents over its document limit, not checked before it ended, or that
timed out. **Continue scan** now visits and checks them and adds them to the
same report, for every report that missed something, not only one that
Axcess closed mid-scan ("Not finished").

The person may change the limits for the new run: Maximum pages to add (or
every page), Maximum link depth, Maximum documents to download (or every
document). They may also leave pages or documents out of the run. Every
other setting (checks, WCAG version, scope, browser name) stays the
report's own: its evidence so far was gathered with them.

## Controls (developer's choice, 2026-12-18)

- Report summary, under "Pages visited": a line saying what was not
  checked yet, then **Continue scan**.
- Documents tab, under the "Could not check" number: the same line and
  button, opening the same dialog.
- Reports list: unchanged. Continue scan replaces Scan again only for a
  report that is Not finished.
- One modal dialog for every case (it replaces `window.confirm`).
- "How this scan ran" lists each run: when, the limits, what it added, how
  it ended.

## Decisions taken while building

- Each run is recorded in `scan_runs` (migration 0053): a continued run
  has its own limits, and the page limit already counts per run
  (`CrawlSummary.pages_fetched` starts at 0), so one "Maximum pages" no
  longer describes a continued report.
- Sign-in reports (`resumable: false`) are not continued: their signed-in
  browser is gone. They get a sentence, not a button.
- Pages that loaded with an error status (a 404) are pages visited, not
  missed. Pages whose load failed (`failed` jobs) are tried again, as
  Continue scan already did.

## Status

| Step | Status |
| --- | --- |
| 1. `scan_runs` migration, storage, run start in `run_crawl`, coverage by run | done |
| 2. Missed work counts, wider eligibility, request options, queueing, route, action catalogue | done |
| 3. Frontend: dialog, summary line, Documents line, runs in "How this scan ran" | done |
| 4. Tests (not run until a merge is asked for), docs | done: tests written, not run yet |
| 5. The developer's changes of 2026-12-19: every main button light blue in dark mode; Continue scan an underlined link-look button with no icon, everywhere, ending the sentence "131 pages not visited yet, continue scan."; "Sign in to Google for Google files" in the dialog (continue route opens the Google window, `ContinueWithGoogle`, the Google start route continues the report, Google files that answered 401 are reopened; `axcess scan continue --google-sign-in`) | done: tests written, not run yet |
| 6. Sitemaps (2026-12-19): more names (`sitemaps.xml`, `wp-sitemap.xml`) in the scan's folder and each folder above it; sitemaps looked for in the folders of the pages a crawl finds (`SitemapReader`, `FolderQueue`, `_read_folder_sitemaps`), since a sitemap can be in any folder; a scan still never visits past its page limit, and Continue scan's page limit starts at the pages waiting (`starting_page_limit`) | done: tests written, not run yet |
| 7. Sitemaps, the developer's follow-up (2026-12-19): where pages point comes before guessing (`sitemap_hints`: a sitemap a page links to, the home folder a page names, such as WordPress's `wp-json` link, checked on 3 rossweb pages), guesses last and capped at 10 folders (`MAX_SITEMAP_GUESSES`); the sitemap search goes on past the page limit, reading sitemaps only, and the progress page says "Reading the site’s sitemaps" then (`reading_sitemaps` stage) | done: tests written, not run yet |
| 8. Pages that did not load (2026-12-19, the developer's request): up to 3 tries in a run for no answer or a "not now" answer (`load_problems`, `queue.try_later`, waits 20 s then 60 s or the site's Retry-After up to 2 minutes); Continue scan tries them again and bot-checked pages too (`retry_failed_pages`, `queue.retry_completed`); why each page was not scanned (`pages.load_problem`, `pages.bot_check`, migration 0054) in Pages visited, its CSV and the Continue scan dialog; the browser waits out a bot check (15 s, 60 s in a shown window) and keeps the real page's answer; "Scanning browser window" in the Continue scan dialog and `axcess scan continue --browser-window`; the start-page notice names the bot check and now shows on the report (it never showed before) | built: tests written, not run yet. Bot-check detection checked on 10 real pages (approved 2026-12-19; `tests/real_pages/bot_check_pages.py`): AWS WAF's check (HTTP 202, empty page) was missed, now caught by its header (`bot_check_from_headers`); after the fix 7 of 7 checks caught by a plain request, 6 of 6 in a hidden browser, no false alarm on 3 real pages, Stack Overflow's check cleared by itself in 12 s and the wait kept the real page |
| 9. Continue scan reads the sitemaps not read (2026-12-19, the developer: "when doing continue scans, if sitemap is not scanned you need to scan it"): where pages point is kept with whether each was read (`crawl_sitemap_places`, `scans.sitemap_places_kept`, migration 0055, `audit.db.sitemap_places`); a continued run reads the unread ones first and not the read ones again; a report made before finds them in its saved page code (`_recall_sitemap_places`); the dialog and the summary count "sitemaps not read yet". A continued run reads them before the start's sitemaps, which could otherwise use up the reader's caps every run on a large site (`_read_kept_places`); a place the caps cut short is not kept as read (`_read_one_place`), both found in a review on 2026-12-21. A sitemap whose download failed counts as read (the reader keeps no failures) | built and tested 2026-12-21: `test_continue_reads_sitemaps.py` and two two-run crawls in `test_crawl_coverage_orchestrator.py`, which fail on the code before the review |
| 9. Scans wait in line (2026-12-19, the developer's request): a New scan or Continue scan started while another runs waits instead of being refused, and starts by itself when the scans before it end; bars on Reports with Cancel scan, a sentence over Start scan and Continue scan, the next scan on a running scan's page; `axcess scan waiting`, `scan cancel-waiting`. Research and decisions: `docs/internal/scan-queue.md` | built; committed 2026-12-21 at the developer's request ("commit this branch"). Tested 2026-12-21: `test_scan_queue.py`, `test_scan_queue_routes.py`, the unit suite and `test_routes.py` pass; API goldens regenerated |
| 10. Waiting scans are kept when Axcess quits (2026-12-22, the developer: "can you make axcess remember its queued scans, so it would resume?"): the line is stored in `waiting_scans` (migration 0056, `audit.db.waiting_scans`) as the person's choices, never a password, and its first scan starts when Axcess opens (`_start_kept_waiting_scans`). A scan with a password in its start address stays in memory only, is forgotten at a quit, and its bar says so (`kept_if_axcess_quits`). The scan running at the quit first stayed "Not finished"; row 11 changed that. Continue scan's route and a waiting Continue scan share `_continue_config`. Design: `docs/internal/scan-queue.md`, "Keeping the line when Axcess quits" | built; committed 2026-12-22. `make lint`, `make typecheck` and `make frontend-build` pass. Tests written (`test_scan_queue.py` rewritten, new cases in `test_scan_queue_routes.py`, `test_actions.py`, `test_reports_table.py`, `test_new_scan_form.py`; the OpenAPI golden updated by hand and checked against the app's schema) and not run yet |
| 11. The scan running when Axcess quits carries on first (2026-12-22, the developer: "sure", to carrying on by itself at the front of the line; "how would a sign in scan being handled? … open login browser again?"; "same for google sign in"): `ScanQueue.put_first` and `carries_on` (in migration 0056), with what the run's limits had left (`continuing.carry_on`). A crash carries on only if the run had finished a page. A scan that used a sign-in (site, Google, or a password in the start address) gets a "Not finished" bar on Reports with Continue scan. Continue scan now works for sign-in reports: it opens the sign-in window again (`_open_site_sign_in`, shared with New scan). `ContinueWithGoogle` is now `ContinueAfterSignIn` | built; committed 2026-12-22. `make lint`, `make typecheck` and `make frontend-build` pass, and a scratch run of quit, crash, stop and sign-in on a throwaway database behaved as written, with fake crawls and a fake sign-in window. The developer then found that a continued sign-in scan ended at once: pages held by the closed run's workers were not freed. Fixed (`queue.release_scan`), and checked with a real sign-in scan of 5 pages, closed after 1 and continued from its bar: all 5 visited. Checked in a real Axcess on a small local site too: a quit with one scan running and one waiting, and a crash; both carried on and ended at their limits. The progress count of a continued run now counts that run's page limit on top of the pages the report had (`pageLimitOf` in `lib/scanProgress.ts`). Tests written and not run yet; both API goldens updated |
| 12. A page the scan stopped in the middle of (2026-12-25, the developer: "when starting again, axcess starts from what was running before, and rerun the check that is not written down"): each check's result is written down as it ends (`page_progress`, migration 0060, `audit.crawler.page_progress`). A visit after a crash, a quit or Continue scan runs only the rest. Continue scan queues such pages and counts them, "1 page not fully checked yet" (`pages_half_checked`). See "In the middle of a page" in `docs/internal/architecture.md` | built; tried in the real app (see the pull request); tests written and not run yet: `test_page_progress.py`, `test_continue_half_checked_page.py`, two in `test_continue_missed_work.py` |

Left for a merge: run the gates in AGENTS.md ("Verification"), which have
not run on this branch, and try the feature on a real report in the app
(stop a scan early, then Continue scan with a larger page limit, and once
with the Google sign-in on, and a whole-site scan of a site whose folders
have their own sitemaps, such as rossweb.bus.umich.edu). The API goldens (`tests/ui/golden`) are out of
date since step 2: the continue request's fields, the scan detail's
`continuing` and the Google sign-in's `continues_report`. Regenerate them
with `AUDIT_UPDATE_GOLDEN=1` (see `tests/ui/_golden.py`) and review the diff.
