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

Left for a merge: run the gates in AGENTS.md ("Verification"), which have
not run on this branch, and try the feature on a real report in the app
(stop a scan early, then Continue scan with a larger page limit).
