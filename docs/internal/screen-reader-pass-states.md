# Listening to Axcess with Orca: every page and state

Step 3 of [the plan](screen-reader-pass-plan.md): the list each round works
from, and how to make each state. Read from the code of 2026-12-08 by a helper
agent, and not run, so a state can be missing or worded a little differently.
What was heard is in [the findings](screen-reader-pass-findings.md).

`scripts/screen_reader/listen.py` makes most of them: `data` picks a made-up
set of reports, `answer` and `change` stand in for the server.

## Rules for every page

- Any non-2xx with JSON {error:"..."} or {detail:"..."} shows that text verbatim. Otherwise the text is "Axcess could not complete this request (error N). Try again later. Details: ...".
- To force an error state, make the named API path return 500 (or 404 where noted).
- Delete and Stop use window.confirm. Delete's confirm is skipped if Settings > Time and safety > confirm-delete is off (localStorage "axcess.preferences").
- Pages with no scan gate: /findings/:id, /scans/:id/protected*, /about, /settings*, /coverage*, /welcome/ai, /tracking, /scans, /scans/new.

## Not linked, or only a redirect

- Redirect only: "/" to /scans. /scans/protected/new to /scans/new?mode=login. /scans/:id/review, /manual-checks and /handoff to /scans/:id/issues. /scans/:id/diff to /scans/:id/compare/changes?compare_to=. /scans/:id when a report exists to /issues. /scans/new?mode=login&scan=N to /scans/N. A protected report under any other /scans/:id/* goes to /scans/:id/protected.
- Nothing links to these: /tracking (type the URL; it is not in the palette). /scans/:id/issues/:key/pages (its only in-app link is "Back to pages with this issue type", on the Screenshots-not-found card). Dashboard.tsx (no route, no import).
- Only reachable through a filter or button: /scans/:id/findings (Issues link "Images (N)" when ?finding_type=alt_text, or A11y "Images (image text check)"). /scans/:id/a11y (Issues link "Rule check issues by WCAG criterion" when ?finding_type=wcag or click_through). /findings/grouped (Findings button "Group by issue type"). /a11y/by-rule (A11y "Group by rule"). /findings/:id (Findings "Image #N").

## Round 1

### The frame (components/AppShell.tsx and friends)

| Part | State | How to make it |
|---|---|---|
| Page top | Skip link "Skip to main content" | First Tab press on any page |
| Route loader | "Loading page…" | Reload any route, throttle network (lazy chunk) |
| Side menu, desktop (md+) | Expanded: wordmark "axcess", collapse button, "New scan" and "Search" buttons, "Reports", foot links "Give feedback" (new window), "Coverage", "About", "Settings" | Default |
| Side menu | Collapsed icon-only rail | Collapse button, or Ctrl/Cmd+B (shortcuts on). Its name and tooltip are the same words, with the shortcut only while shortcuts are on |
| Side menu | Status text "Sidebar shown" / "Sidebar hidden" | After Ctrl/Cmd+B |
| Side menu | Current-item marking: Reports on /scans*, /findings/*; New scan on /scans/new; foot links on their own path | Visit those routes |
| Narrow (<md) | No side menu. Top bar has menu button ("Open menu"/"Close menu") | Resize below 768px |
| Narrow menu | Dropdown with Search, Reports, Give feedback, Coverage, About, Settings. Closes on Esc, outside click, focus leaving, navigation | Press the menu button |
| Top bar, outside a report | Logo (narrow only) and "New scan" button | Any non-report route |
| Top bar, report route | Trail: "Reports" > site or "Report #N" > crumbs. Narrow shows only one step up | Open any /scans/:id/... |
| Trail variants | Extra crumbs for issue, page, document and image names | Add ?origin=&back= or ?context=&contextTo=; names come from the issue-detail, page, document and image APIs |
| Trail | "New scan" with no scan id | /scans/new |
| Document title | "<route> · Axcess" ("Scan status", "Page not found", "Product roadmap"…) | Navigate |
| Framed (inside a Compare panel) | No side menu or top bar, only the page plus a "<route> page loaded" status | Compare reports second panel |
| Shortcuts | Ctrl/Cmd+K Search; Ctrl/Cmd+B sidebar (md+); Alt+1 Reports, Alt+2 About, Alt+3 Settings; "?" opens shortcuts, not while typing in a field | Settings > Keyboard > shortcuts on. Off disables all |
| Keyboard shortcuts dialog | Rows: Search everything, Show or hide the sidebar, Go to Reports/About/Settings, Show this list; footer "Turn these off in Settings if they clash with your assistive technology." Closes with X or Esc | Press "?" |
| Search palette | Empty query: "Go to" (Reports, New scan, Coverage: What Axcess checks, Coverage: What Axcess found, About Axcess, Settings) + "Reports" list (each "<site>", "Report #N · Scanning/Complete/Failed/Stopped/Not finished") + hint row "↑↓ move / ↵ open or change / ⌘K or Ctrl+K opens search anytime". First result pre-selected | "Search" button or Ctrl/Cmd+K. GET /api/scans |
| Search palette | Extra group "Issue types" | Open it on a /scans/:id/... route. GET /api/scans/{id}/issues |
| Search palette | Typed query: matching "Go to" rows, "Change a setting" (up to 4 "Label: Option" rows, tick + "Current setting"), "WCAG criteria" (up to 6, may say "WCAG 2.2 only.") | Type e.g. "contrast", "motion", "1.4.3". Criteria: GET /api/coverage/checks?version=2.1 and 2.2 |
| Search palette | Green "<Name> is now <Option>." with palette still open | Choose a setting row |
| Search palette | No match: "Nothing matches “<q>”. Try a site name, a report number, an issue type, or a setting." | Type gibberish |
| Search palette | Groups silently missing if their API failed (no error shown) | Make GET /api/scans, /issues or /coverage/checks fail |
| Running notice (/scans only) | Banner "Scanning <site> · N% checked (x of y …)" with bar and "View progress"; % and bar only once pages are found | GET /api/sites returns a scan with status "running"; polls GET /api/scans/{id} every 3s |
| AI welcome gate (/ and /scans) | "Loading settings…" | GET /api/ai/preferences slow |
| AI welcome gate | Redirect to /welcome/ai | GET /api/ai/preferences returns {enabled, choice_recorded:false} |
| AI welcome gate | Banner above Reports: "AI settings could not be loaded. You can still read reports and use regular checks. Open Settings → AI features to try again." | GET /api/ai/preferences returns 500 (a 404 shows nothing) |
| Report gate | "Loading report…" (also while identity is checked) | Any report route |
| Report gate | Card with a heading and "Go to Reports": "Report not found" (404), or "This report could not load" with the details | GET /api/scans/{id} fails |
| Report gate | The same card, "Axcess could not confirm your access" | Scan has protection.mode "protected" and GET /api/protected-scans/identity-context fails |
| Report gate | Redirect to /scans/{id}/protected | Same scan, identity OK |
| AI status line (Settings, Settings/AI heading, blocked notes on Page details and Inspector) | "AI is not set up" / "AI is off" / "AI is starting" (+ "Loading <models>. This can take a minute.") / "AI is on" (+ size and "isolated, stays on this computer"; optional memory warning) / "AI has stopped" (+ reason text and button "Start AI again") | GET /api/ai/plan (current null = not set up), GET /api/ai/preferences enabled false = off, GET /api/ai/runtime {starting|running|error, reason} polled 5s (2s starting) |
| AI status | After "Start AI again": "Starting AI. You can keep browsing."; failure "AI could not start. Try again, or check AI features in Settings." plus result labels (model missing, not isolated, busy…) | Press the button; POST start returns those results |
| AI status | Nothing drawn | GET /api/ai/plan fails (404 on non-desktop) |

### /scans (Reports)

| Part | State | How to make it |
|---|---|---|
| Page | Loading "Loading reports…" | GET /api/sites slow |
| Page | Error "Could not load reports. Refresh the page to try again." | GET /api/sites non-2xx |
| Page | Empty "No reports yet" + "Start a new scan" | /api/sites empty and no sign-in scans |
| Table | Sites table: Site / Scanned / Issue types / Issue occurrences / Pages / Rule check / Actions. Default sort completed desc | 1+ sites |
| Sort | Any column, asc or desc | ?sort=site_asc, completed_desc, kinds_, issues_, pages_, checks_ |
| Search | "N of M sites match “q”." plus empty row "No sites match “q”." | ?q= |
| Empty list, no search | "No public reports yet." | Only sign-in scans exist |
| Paging | "Showing a–b of N sites · Page x of y" | More sites than Settings > Rows per page (10/25/50); ?page= |
| Row expand | Site row open, showing its scans ("Report #N", badge Scanning/Failed/Stopped/Not finished when not complete) | ?open=<site_url> (repeatable), or toggle. View remembered in localStorage "axcess-reports-view" |
| Row | "No report yet. Expand the site to open its other scans." | Site with no most_recent_report |
| Row counts | "plus N hidden"; "Counting" (GET /api/scans/{id}/issue-counts loading); "Not counted" (non-report scan or counts error); Rule check cell "Not recorded" | Mixed data or failing issue-counts |
| Row action | "Open latest scan" | Site has a report |
| Row action | "Scan again" (to /scans/new?from=ID) | Scan cannot continue |
| Row action | "Continue scan" | Scan has can_continue true |
| Continue | window.confirm "Continue report #N (site)?..." then POST /api/scans/{id}/continue; success goes to /scans/{id} | can_continue and start_address_sign_in false |
| Continue (sign-in start address) | Dialog "Continue report #N (site)?" with "User name", "Password", "Cancel continuing", "Continue scan"; pending "Continuing…"; error text | can_continue and start_address_sign_in true |
| Compare with | Menu of the other reports of that site | Only if more than one report |
| Delete | window.confirm "Delete report #N (site)?..."; pending "Deleting…"; red error above the table; DELETE /api/scans/{id} | "Delete" button |
| Delete | Button disabled (tip "Stop the scan before you delete this report.") | Scan status running |
| Sign-in scans section | "Checking access to sign-in scans…" | identity-context loading |
| Sign-in scans | "Loading your sign-in scans…" | GET /api/protected-scans loading |
| Sign-in scans | Empty card "No sign-in scans yet. Before you start one, the site owner must approve which pages you scan. You also need a test account with only the access it needs (least privilege)." | /api/protected-scans returns reports [] |
| Sign-in scans | Table: Report / Status (Waiting for sign-in, Sign-in needed, Scanning, Complete, Failed, Stopped) / Environment and data classification / Pages / Issue occurrences / Updated / "Open sign-in scan"; paging ?protectedPage= | GET /api/protected-scans reports[] |
| Sign-in scans | Section absent | Identity not ready |
| Buttons | "Start a new scan", "New sign-in scan" (goes to /scans/new?mode=login) | Always |

### /scans/new (New scan)

| Part | State | How to make it |
|---|---|---|
| Page | Blank until two checks finish | First visit with no mode/scan/sign_in/google_sign_in param. GET /api/local-sign-ins/current and GET /api/google-sign-ins/current |
| Page | Jumps straight to a sign-in card | Either current call returns a sign_in with status opening_browser or awaiting_authentication (URL becomes ?mode=login&sign_in=ID or ?google_sign_in=ID) |
| Tabs | "Public website" / "Site with a sign-in or two-step sign-in (2FA)" (Left/Right/Home/End) | Default. ?mode=login selects the second |
| Sign-in tab disabled | Tab dimmed, reason under the tabs (default "Sign-in scans are not available on this server."), link "See how to set up sign-in scans" | GET /api/capabilities/protected-scans returns available false and local_available false |
| Prefill banner | "Loading the settings from scan N…" then "Axcess copied the settings from scan N. Check them, then start the scan again." (login version adds "Axcess never saves your sign-in…", typed user agent adds "Axcess does not keep a browser name you typed…") | ?from=ID. GET /api/scans/{id}/settings; snapshot.mode may switch the tab |
| Prefill banner | "Axcess could not load the settings from scan N. The form shows the default settings instead." | GET /api/scans/{id}/settings fails |
| URL prefill | Address filled | ?url= |
| Scope line | Idle "Enter a website address to see what will be scanned." | Empty address |
| Scope line | "Checking the address…" | Type; debounced 400ms; GET /api/scope-preview?url=&whole_host= |
| Scope line | "Will scan <host><path> and every page under it." / "every page on <host>." (+ "Axcess added a slash (/)… nearby sections of the site are not included by mistake.") | Preview ok (path_prefix, auto_slash_added, whole_host) |
| Scope line | Error text, or "Axcess could not tell what to scan from this address. Check the address and try again." | Preview returns {error} or fails |
| Address | https:// added | Blur the field |
| Groups | Four collapsed groups: "Pages to scan", "Checks", "Local AI checks", "Speed and browser window" | Default. A group opens when a validation error names a field in it |
| Summary card "What this scan will do" | Rows Website, Pages to scan, Standard, Checks that run, Not included; badge "Default settings" or "Customized"; button "Reset to default settings" (customized only); a "Summary updated…" message after changes | Change any option. Card is below the form on narrow screens |
| Pages to scan | Switches "Scan the whole website", "Follow links to subdomains", "Ignore the site’s robots.txt rules", "Don’t keep a saved copy of each page", "Scan every page it finds" | Toggle |
| Pages to scan | "Maximum pages" disabled with "Off while the scan visits every page it finds." | Turn on "Scan every page it finds" |
| Pages to scan | Fields "Maximum pages", "Maximum link depth" | Edit |
| Search box | Checkbox "Use a search box to find more pages" opens "Search settings": search page address; per field find-by label or selector, text box or drop-down, value, "Remove search field N" (when >1); "Add search field" (disabled at 6); "Press a search button" (+ target); "Search result locator (CSS selector)"; "Open more pages of results" (+ target); "Maximum results" 1–50; "Maximum result pages" 1–5; required confirm "I allow Axcess to type these searches and click the results…" | Tick it. Checkbox is disabled while Fast scan is on |
| Search box | Alert "To use search, turn off Fast scan." | Search on plus Fast scan on |
| Checks | Pills Level A/AA/AAA; WCAG version 2.1/2.2; "Rule check tool: axe / Alfa / Both" | Default |
| Checks | Alfa and Both disabled, hint "<Alfa> is not available: <reason>.", engine forced to axe | GET /api/capabilities/alfa returns available false |
| Checks | Switches "Open menus, tabs, and pop-up windows (…)", "Check for keyboard traps", "Check that keyboard focus is never hidden", "Check the page code…", "Check narrow screens and zoom", "Check the documents the pages link to" | Toggle. The menus switch is disabled ("Not available with Fast scan. Turn off Fast scan to use it.") when Fast scan is on |
| Checks | "Sign in to Google for Google files" appears; document hint adds the Google Drive robots note | Document check on (note: robots followed) |
| Checks | Radios "Don’t check forms" / "Check forms, and stop them from being sent" / "Check forms, and send empty ones to this site" | Choose |
| Local AI checks | "Read text inside images (OCR)" disabled | GET /api/capabilities/local-analysis ocr.available false |
| Local AI checks | "Compare image text with alt text (vision model)" disabled; hint shows model name and size, the reason, or "Checking whether the vision model is ready…" | OCR off, or vision.available false, or still loading |
| Local AI checks | "AI review of wording" disabled | semantic.available false |
| Local AI checks | "Check motion and animation", hint "AI is off; only the regular browser checks run."; vision and wording forced off | local-analysis ai_enabled false |
| Speed | "Page requests per second", "Pages at once (workers)" (Alfa memory note with Alfa/Both) | Edit |
| Speed | "Fast scan" (turning it on turns click-through off), "Show the scanning browser window" | Toggle |
| Speed | Select "Browser the site sees (user agent)": Chrome (default), Axcess, presets, "Type your own…" shows a text field; others show a "Sends: …" line | Choose |
| Validation box | Red "The scan could not start / Fix these problems, then start the scan:" with links to fields | Press "Start scan" with bad input |
| Validation message | "Enter a website address to start from." | Empty address |
| Validation message | "Use a web address, such as example.edu. Axcess only scans web pages." | Non-http scheme |
| Validation message | "<label> is empty. Enter a whole number from 1 to N." / "must be a whole number" / "must be at least 1" / "can be at most N for a public website scan" | Bad Maximum pages / Maximum link depth. Public caps 20,000 pages and depth 20; sign-in caps 10,000 and 20 |
| Validation message | "Type the browser name (user agent) to send, or choose one from the list." / "can be at most 512 characters" / "can use only English letters, numbers, spaces and keyboard symbols, on one line." | Custom user agent bad |
| Validation message | Server text in the same box | POST /api/scans returns 4xx/5xx with {error} |
| Submit | "Start scan" then "Starting scan…" and the note "Watch the progress, or come back later. Axcess saves the report as it goes." | Valid input; POST /api/scans returns {scan_id} and goes to /scans/{id} |
| Submit | Google card appears (?google_sign_in=ID) | POST /api/scans returns {google_sign_in:{sign_in_id, already_waiting}} |
| Sign-in tab | Different defaults (robots ignored, OCR off, forms off, 4 workers, 1 req/s); blue box with checkbox "The site owner allows this scan, and I will sign in with a test account…"; label "Website address to scan after you sign in"; scope line ends ", after you sign in."; "Scan the whole signed-in website" | ?mode=login or second tab |
| Sign-in validation | "Confirm that the site owner allows this accessibility scan." | Submit without the checkbox |
| Sign-in validation | "Start the address with https://. Sign-in scans only run over a secure connection." / "Remove anything after a ? or #, and any user name or password, from the address." | Bad address in sign-in mode |
| Sign-in OCR | Under the OCR switch, an orange checkbox "Save images from signed-in pages, and their text, on this computer" (hint differs with vision on or off); error "Before you turn on reading text inside images, confirm where Axcess saves the images and their text." | Turn OCR on in sign-in mode and submit unticked |
| Sign-in limits | Workers capped at 8, rps at 5 (messages as for other caps) | Exceed them |
| Sign-in submit | "Open browser to sign in" / "Opening browser…" with the note "A window opens for you to sign in. The scan starts when you press “I’m signed in”." | POST /api/local-login-scans returns the sign-in state; URL becomes ?mode=login&sign_in=ID |
| Tab switch | Clears sign_in/scan/google_sign_in and rechecks the current sign-in | Click the other tab |
| Sign-in card (GET /api/local-sign-ins/{id} polled every 1s) | Header "Sign-in", or "Step 1 of 2: sign in to the site" / "Step 2 of 2: sign in to Google"; line "You have a sign-in in progress for <host>." | ?sign_in=ID |
| Sign-in card | Extra line "Axcess keeps one sign-in at a time, so it shows the one in progress instead of opening another window." | Submit while one is waiting (already_waiting true) |
| Sign-in card face | "Opening the sign-in window" / "A Chromium browser window should open on this computer." Only "Cancel sign-in" | status opening_browser |
| Sign-in card face | "Sign in using the Chromium window", box "Finished signing in?", list "What happens when you start", buttons "I’m signed in, start scan" and "Cancel sign-in" | status awaiting_authentication and window_open true |
| Sign-in card face | "The sign-in window is closed" / "Axcess has kept your sign-in, so you can start the scan or reopen the window.", gray limit box ("…memory only…N minutes"), buttons start / "Reopen sign-in window" / Cancel | awaiting_authentication and window_open false (close the Chromium window) |
| Sign-in card, Google step | Step 1 button becomes "I’m signed in to the site, next: sign in to Google" and the list is "What happens next" | Scan setting "Sign in to Google for Google files" on (settings.google_sign_in true) |
| Sign-in card, Google step | Faces "Opening the Google window", "Now sign in to Google" (list; "I’m signed in to Google, start scan", Cancel), "The Google window is closed" (forget text; start, "Reopen Google window", Cancel) | The state's google object present, status not failed; POST /api/local-sign-ins/{id}/google |
| Sign-in card | Red box on step 1 | google.status failed with an error |
| Sign-in card | Pending text "Starting the scan…", "Reopening the window…", "Opening the Google window…", "Cancelling…"; red error boxes | POST /start, /reopen, /google, /google/reopen, /cancel in flight or failing; GET status error (non-404) |
| Sign-in card | Goes to /scans/{id} | POST /api/local-sign-ins/{id}/start returns {scan_id} |
| Form notice (blue) after card | cancelled: "You cancelled the sign-in. Axcess closed the sign-in window and forgot your sign-in. Your settings are still filled in." | Press "Cancel sign-in" |
| Form notice | expired: "Your sign-in was kept for N minutes without use, so Axcess forgot it. Select “Open browser to sign in” to sign in again." | Status expired |
| Form notice | failed: "Axcess could not open the sign-in window. Check the website address and that Chromium for Playwright is installed, then try again." | Status failed |
| Form notice | gone: "This sign-in has ended. Axcess keeps a sign-in only in memory, so it ends when Axcess quits. Sign in again to start a scan." | GET /api/local-sign-ins/{id} returns 404 |
| Form notice | Extra "Axcess also signed out of Google and deleted the Google browser’s data." | Google used and ended cancelled or expired |
| Google card (public tab, ?google_sign_in=ID, GET /api/google-sign-ins/{id}) | Header "Google sign-in"; extra line "Axcess keeps one Google sign-in at a time, so it shows the one in progress instead of opening another window." | Start a scan with the Google sign-in option on |
| Google card face | "Opening the Google window" ("A Chromium browser window should open on this computer, on Google’s sign-in page.") | status opening_browser |
| Google card face | "Sign in to Google" + "What happens when you start" (3 bullets); "I’m signed in to Google, start scan", "Cancel Google sign-in" | Window open |
| Google card face | "The Google window is closed" + "If you do nothing, Axcess signs out of Google and deletes that browser’s data after N minutes."; start, "Reopen Google window", Cancel | Window closed |
| Google card | Pending "Starting the scan…", "Reopening the Google window…", "Cancelling…" | POST /api/google-sign-ins/{id}/start (returns {scan_id}), /reopen, /cancel |
| Google notice | cancelled: "You cancelled the Google sign-in. Axcess signed out of Google, closed the window and deleted that browser’s data. Your settings are still filled in." | Cancel |
| Google notice | expired: "The Google window was closed for N minutes, so Axcess signed out of Google and deleted that browser’s data. Your settings are still filled in." | Status expired |
| Google notice | failed: "Axcess could not open the Google window. Check that Chromium for Playwright is installed, then try again." | Status failed |
| Google notice | gone: "This Google sign-in has ended. Axcess keeps it only while Axcess runs. Start the scan again to sign in again." | GET returns 404 |

### /scans/:id (a scan's page; GET /api/scans/{id}, polled 2s while running)

| Part | State | How to make it |
|---|---|---|
| Page | "Loading the scan…" | Slow GET |
| Page | Red card with the error message | GET /api/scans/{id} fails |
| Running, sign-in card | Card "Sign-in scan #N": "Axcess is setting up your signed-in session for the scan. Pages appear below once it starts." (verifying_authentication) or "Axcess is scanning in your signed-in browser. Leave the browser window open until the scan finishes." (scanning, browser not backgrounded); else nothing | Sign-in scan with status running. GET /api/local-login-scans/{id} |
| Running, progress | "Scan in progress" + site, "Report #N", "Started <time>"; card "Finding and checking pages"; big "N% checked · x of y …" | status running; progress {stage:"scanning", discovered, completed, pending, leased, failed} |
| Running | Card title "Preparing your report" | progress.stage "preparing_report" |
| Running | Red button "Stop scan" (window.confirm "Stop this scan? Axcess will not check the pages that are still waiting."; pending "Stopping…"; refused: "Axcess could not stop this scan. Try again. Details: …" under it; POST /api/scans/{id}/cancel) | Press it |
| Time left | "Estimate appears after two pages are checked" / "Usually less than 30 seconds" / "Working out the time from how fast pages load" / "X to Y for the pages found so far" | progress.eta.state estimating, finalizing, range (min_seconds, max_seconds) |
| Steps | "Find pages" / "Check pages" / "Prepare report", each Done, In progress or Waiting with a detail | Follows progress.stage |
| Details | "Show details" / "Hide details" opens "Checks you chose" (chips Not chosen/Waiting/Checking/Done/Partly done/Did not run/Not recorded) | methods_used[{key, enabled, state, result}] |
| Live updates | "On. This page checks every 2 seconds." / "Checking for new scan activity…" / "Live updates paused. The scan continues in the background." with "Pause live updates" / "Resume live updates" | Details open, press the button |
| Pages table | "Pages and checks" (or "Pages" if per-check tracking is unavailable); columns Page, Status (Being checked / Checked / Waiting), a column per check (Done/Checking/Waiting/Not run/Not recorded), maybe "Document check" | progress.recent_pages, in_flight_pages, page_checks[] |
| Pages table | "Starting the first page…" / "All pages are checked. Axcess is putting the report together." | No pages yet / stage preparing_report |
| Completed | Redirects to /scans/{id}/issues | status completed |
| Stopped / failed / not finished with pages | Redirects to /issues (shows a report) | status failed or interrupted and page_count > 0 |
| Stopped / failed / not finished, no pages | "Report #N" + seed URL; card "No report was produced": "This scan ended with the status <Failed|Stopped|Not finished> before any page finished. Axcess did not create a report."; "Why it failed: …" | status failed or interrupted, page_count 0. failure_reason set for the last line |
| No-report buttons | "Change settings first" (to /scans/new?from=ID, with mode=login if GET /api/scans/{id}/settings says login; to /scans/new?url=... if that fails) and "Scan again with faster settings" (not for sign-in scans; pending "Starting the scan again…") each with a hint line | Same state. POST /api/scans |
| No-report error | "Axcess could not start this scan again: <msg>" | POST /api/scans fails |
| Blocked | Red notice "The website returned an error (HTTP <status_code>), “<title>”. Axcess could not get past the start page, so report N is incomplete. Try again on a different network: start a new scan. If the site needs you to sign in, and you have permission, use a sign-in scan." (also shows above the Issues summary) | blocked {status_code, title, seed_url, page_count} set on GET /api/scans/{id} |

## Round 2

all under ProtectedReportGate; tabs Issues / Images / Documents / "Compare reports" — last only if has_other_reports, hidden when framed

| Route | State | How to make it |
|---|---|---|
| /scans/:id/issues | Loading "Loading issues…" | Slow GET /api/scans/{id}/issues |
| /issues | Error "The Issues table could not load. Nothing in the saved report has changed. Reload the page to try again." | GET /issues or /scans/{id} fails |
| /issues | Summary numbers: Issue types, Issue occurrences, Pages visited ("of N" when coverage.pages_found, "N pages could not be loaded" when error_count > 0, link "List the pages visited") | Normal; blocked notice also shows here |
| /issues | Empty "Axcess found no issues. That does not mean the site meets WCAG, because some checks may not have run. See “What was checked”, below this table." | issues rows [] |
| /issues | "No issues match these filters. Clear a filter to see more results." | Filters or search yielding none |
| /issues | Search "Search issues" | ?q= |
| /issues | Filter "Filter issues" with chips and "N of M shown" | ?conformance=A,AA,AAA,BP; ?type=<How sure: Mostly sure, Measured, Not sure, For information>; ?finding_type=wcag ("At page load") / click_through ("After clicking") / alt_text ("In an image") |
| /issues | Link line "Images (N)" or "Rule check issues by WCAG criterion" | ?finding_type=alt_text, or wcag/click_through |
| /issues | Sort: columns Issue type, How sure, Priority, Issue occurrences, Affected pages, Where it shows, WCAG; line "Sorted by …" + "Back to recommended order" | ?sort=conformance or <key>_<asc|desc> |
| /issues | Paging | ?page= |
| /issues | Closed sections: "What was checked", "How this scan ran" (How it ended, Pages found/visited, Found but not visited, pages that could not load, page states opened by clicking, limits; "Why it failed", "Note from Axcess"), glossary "What “Mostly sure”, … mean", "Delete this report" | Open each |
| /issues | Export menu (see Round 4) | "Export report" button |
| /issues | Delete: window.confirm, then DELETE /api/scans/{id}, goes to /scans; error "The report was not deleted. Try again. Details: …" | "Delete report" |
| /issues | Delete disabled, "Stop the scan before you delete this report." | status running |
| /scans/:id/issues/:issueKey | Loading "Loading this issue type…" / "Loading pages…" | GET /api/scans/{id}/issues/{key}?sort=occurrences_desc |
| issue detail | Scan error card; "Issue type not found" + "Back to the Issues table" (404); "The details of this issue type could not load. Nothing in the saved report has changed. Reload the page to try again." | The matching GET failing, 404 for a bad key |
| issue detail | Header with title, conformance badge (hidden when informational), "WCAG x.y name (also …)", How-sure label; "Issue guidance" button opens a dialog (What it is / What Axcess found, WCAG level, Priority, Occurrences, Affects, Difficulty, Who fixes it, How to confirm, How to fix, "Done when") closed with X | Press it |
| issue detail | Pages table: "Search pages" ("N of M pages match."), columns Page title, Page URL, Occurrences, Screenshots ("No screenshots" or "N screenshots" link), Status (N <status> chips; hidden when informational), "Checked by a person" | Default sort Occurrences desc; paging |
| issue detail | "No pages have this issue type." / "No pages match that search." | Empty data / search |
| /issues/:key/pages (unlinked) | Same data, heading line "N pages · M occurrences · Full details of this issue type"; note "The same element is also on N other page(s)…" if repeat_page_count > 0; errors "This report could not load. Nothing in the saved report has changed. Reload the page to try again." / "Issue type not found" | Type the URL |
| /issues/:key/pages/:pageId/screenshots | Loading "Loading screenshots…" | — |
| screenshots | "Screenshots not found" + "Back to pages with this issue type" | pageId not in the issue's pages, or the detail errors |
| screenshots | Header links "Open live page", "Page details", "Inspect page"; card "Screenshots of each occurrence": single images or Before/After pairs (form check) | Normal |
| screenshots | "Axcess could not find any of these occurrences on screen, so there are no screenshots." and a trailing "N more occurrence(s) … no screenshot…" | None or some missing |
| /scans/:id/findings (flat Images list) | Header "Images", subtitle "N images · showing M" / "Loading…", buttons "Group by issue type" and "Back to Report #N" | Reach via links above |
| findings | Filter "Filter images", search "Page, alt text, or image text" | ?severity=critical/major/minor/info; ?status=new/reviewing/in_progress/remediated/accepted_risk/false_positive; ?classification=essential/informational/logo/decorative/no_meaningful_text; ?q=; ?page= (200 per page) |
| findings | Status line "N images." / "Loading…" | — |
| findings | "No images match / Clear a filter or shorten your search." | No matches |
| findings | Red card with message | GET /api/scans/{id}/findings fails |
| findings | Row cells "SVG", "No image", "No text found", "Not classified", "Does not apply" | Data variety |
| /findings/grouped | Header "Images, grouped by issue type"; stats Images / Issue types / Issue occurrences / Pages scanned; "N issue types."; "Filter images" | ?status= |
| grouped | Loading "Loading…"; scan error card | — |
| grouped | "No images have this status" or "No images with text to review" ("The image text check found none in this scan, or Axcess has not finished grouping them yet.") | Empty data |
| grouped | Group cards, first 2 open, others closed, each toggles; open shows suggested-fix hint, Severity/Status breakdown, "New status for all:" + "Change status of all N" ("Changing…", "Status changed for N", "Status not changed. Try again."), paged images table, per-row "show pages" | POST /api/findings/bulk-status |
| grouped, reason | window.prompt "Explain why … should be marked “…”. Say what evidence you looked at and why you decided this."; Cancel leaves it; empty reason gives window.alert "You need to give a reason. The status was not changed." | Choose in_progress, remediated, accepted_risk or false_positive |
| /scans/:id/a11y | Header "Rule check issues by WCAG criterion"; buttons "Group by rule", "Images (image text check)"; scope-note card; stats Pages checked (axe/Alfa), Issue occurrences (axe), Failed (Alfa), Not sure (Alfa), Level A/AA/AAA, Best practice | GET /api/scans/{id}/a11y |
| a11y | Loading "Loading…"; scan error card | — |
| a11y | "No rule check ran in this scan" + "Start a new scan" | axe and alfa page counts both 0 |
| a11y | "The rule checks found no issues" | groups [] |
| a11y | Criterion cards: "WCAG x.y.z" link, level, counts, rules with "About this rule" (new window) | Normal |
| a11y drill-down | "← Back to all WCAG criteria"; "Filter issues" (Status with counts); "Loading…" / "N occurrences, most serious impact first."; table Rule, Check, Impact, Page, Element code (HTML), Status select | ?wcag_sc=<sc> (blank value = best practice), ?status=. GET /api/scans/{id}/a11y/findings |
| a11y drill-down | "No occurrences for this WCAG criterion." / "No occurrences have the status X. Show all statuses" | Empty or filtered |
| a11y drill-down | "Status saved" / "Status not saved. Try again."; reason prompt as above | Change a status; POST /api/a11y-findings/{id}/status |
| /a11y/by-rule | Header "Rule check issues by rule", button "Group by WCAG criterion", card "How this page groups issues", stats, "Filter issues" | ?status= |
| by-rule | "No issues have this status" / "The rule checks found no issues to review" ("No rule check ran in this scan. Start a new scan and choose Rule check (axe), Rule check (Alfa), or both." or "The rule checks you chose found nothing to keep. A person still needs to test the site by hand…") | Empty data. GET /api/scans/{id}/a11y/by-rule |
| by-rule | Rule cards open/close; status breakdown; bulk bar (as Grouped); paged occurrences table | POST /api/a11y-findings/bulk-status |
| /findings/:findingId (no gate) | Loading "Loading…"; error card | GET /api/findings/{id} fails |
| finding detail | Crumbs Reports / Report #N / Images / Image #N; "Back to images"; severity chip; "WCAG x" | Normal |
| finding detail | Image card variants: "Graphic in the page code (inline SVG) — It is part of the page itself, so Axcess has no image file to show."; the image; "No saved image file" | has_svg_text / no file |
| finding detail | "What Axcess found": OCR text with confidence %, "No text found", alt text, "Image type, suggested by AI (vision model)" with rationale, "Suggested fix" | Data variety |
| finding detail | Status card: "Change status to:" select, "Save status" (disabled when unchanged or saving), help sentence, hint "Or press a number key: 0 New, 1 …, 5 Not a problem (false positive)" | Keys 0 to 5 outside inputs |
| finding detail | Toasts "Status changed to X", "Status not saved. Try again.", "Status not changed"; "Dismiss message" button if Settings message timing is "never" | Change a status; reason statuses use window.prompt |
| finding detail | Table "Appears on N page(s)": Page, Alt text on that page, Visible without scrolling, Actions; paged | Normal |
| /tracking (unlinked) | Title "Product roadmap"; "Loading the roadmap…"; error card | GET /api/tracking |
| tracking | Table "Roadmap" with filters Section ?view=current/future/ai ("Checked now", "Not checked yet", "AI reviews"), Progress ?status= (Shipped / In progress / Planned, view=ai only), Kind of check ?method= (view=current only), ?sort=sc/name/level/method, ?dir=desc, paging; "Showing X of Y rows · filters"; "No rows match" | Query params |
| tracking | Second table "Checks that run today" (Check, Tool, WCAG criteria checked, Uses AI?), paged, "Loading…" | Same API |

## Round 3

| Route | State | How to make it |
|---|---|---|
| /scans/:id/pages | Loading "Loading pages visited…" | GET /api/scans/{id}/pages?limit=&offset=&sort= |
| pages | "Report not found" + "Go to Reports" | 404 |
| pages | "The list of pages visited could not load. Nothing in the saved report has changed. Reload the page to try again." | Other error |
| pages | Header "Pages visited" + "N pages · X could not be loaded · Y answered with an error"; extra paragraph when scan.error_count differs from not_loaded_count | Normal |
| pages | "Download list of pages (CSV)" ("Preparing list of pages (CSV)…", error "The list of pages could not be downloaded.") | Only when not running, not protected, total > 0 |
| pages | Table: Page, Page load result, Issue occurrences, Images checked, page states opened by clicking, Actions ("Open live page", "Page details") | Sort ?sort= (load default "problems first", or last, occurrences, images, states); ?page= |
| pages | "This report has no saved pages." | total 0 |
| pages | Row variants: "Could not be loaded" with "Not checked" counts (load_result not_loaded); HTTP labels (error_status): "Sign-in required (HTTP 401)", "Access blocked" (403), "Page not found" (404), "Page could not be loaded" (other 4xx), "The website’s server had an error" (5xx); redirect label for 3xx; "Loaded successfully (HTTP 200)"; "Load result not recorded" | Data variety |
| /scans/:id/pages/:pageId | Loading "Loading page details…" | GET /api/scans/{id}/pages/{pageId} |
| page details | 404 "This page is not part of this report. Check the link, or go back to the Issues table."; other "This page’s details could not load. Reload the page to try again. Details: …" | Bad id / 500 |
| page details | Title (page title or "Page details"), "No accessibility problems found on this page" or "N occurrences · M images checked" + URL | Normal |
| page details | Summary "What Axcess found on this page" (failed, need review, images with no alt) | When findings exist |
| page details | "Issue occurrences"/"Accessibility checks" empty: "No check found a problem on this page. That does not mean the page passes, because some checks may not have run. See what was checked, above the report’s Issues table." | No findings |
| page details | Occurrence cards flat, or grouped under "At page load" / "After clicking “<control>”"; card text: help, WCAG or Best practice, source, "Not sure: the rule check could not decide" (cant_tell), "failed a standard test rule (ACT rule)" (Alfa), status chip, failure summary, element code or "Text on the page", "Show me on the live page" (new window), screenshot or "Axcess did not take a screenshot of this occurrence…" | Any finding has revealed_by for the grouped form. A URL with #finding-ID scrolls to the card |
| page details | "Images on this page": "Open the image", chip "No alt text"/"Decorative"/"Has alt text", alt text or explanation, "What the local AI model saw:" | image_occurrences > 0 |
| page details | Closed "How Axcess loaded this page": Page load result, "Opened in a real browser" / "Page code read without a browser (fast scan)", Loaded at | Open |
| Fix suggestion (page details + inspector). Status from GET /api/suggestions/status {enabled, reason: ready/turned_off/database_update_needed/model_unavailable/model_missing, service: private/llama_cpp/ollama, queue_length, scan_running} | Nothing drawn | Suggestions disabled with reason turned_off, or a 404 while disabled |
| suggestion | "Suggest a fix (AI)" button (POST /api/scans/{id}/suggestions) | enabled true, no suggestion (GET …/occurrences/{a11y|image}/{occId}/suggestion returns null) or a cancelled one |
| suggestion | Queued: "<label>. N ahead of it." / "It is next." + note about a running scan + "Stop this suggestion" + "Started N minutes ago. It can take a few minutes."; polls 3s | Record status queued; stop = POST …/suggestions/{id}/cancel |
| suggestion | Running: "…You can keep browsing other issues." | Record running |
| suggestion | Failed: "<failed label>. <error>", "Try again", start button, link "Choose an AI download" (model_missing) | Record failed |
| suggestion | Ready: change sentence, Before/After code, "Copy" ("Copied" / "Your browser blocked copying. Select the text and copy it."), "Suggested styles (CSS)", audience select "Who the suggestion is for", "Was this suggestion helpful?", "Suggest again", "About" note, guidance link, "The AI gave the same code for both options, so it is shown once.", "The scan kept no element code for this occurrence." | Record ready |
| suggestion | "Axcess could not load the AI suggestion for this occurrence. Reload the page to try again." | Suggestion GET fails (not 404) |
| suggestion | "Axcess could not save your answer. Try again." | Feedback POST fails |
| suggestion | "Starting AI. You can keep browsing other issues." / "The AI service could not start. Try again or check AI settings." | Start while AI stopped |
| suggestion, blocked note | "AI fix suggestions are turned on, but the AI models they use are not downloaded. Download them in Settings → AI features…" | model_missing + private |
| blocked note | "…the AI service does not have the model they use (<model>). Ask the person who set up Axcess to add it." | model_missing + llama_cpp |
| blocked note | Tells to run "ollama pull <model>" | model_missing + ollama |
| blocked note | "…needs an update first (run make migrate)." | database_update_needed |
| blocked note | "…the private AI service on this computer is not ready yet. Starting it never downloads anything." plus AI status | private, ready but not up |
| blocked note | "…Axcess cannot reach its AI service. Ask the person who set up Axcess to start it, then reload this page." | llama_cpp unreachable. Each variant has "Change AI features" when the plan exists |
| /scans/:id/pages/:pageId/inspect | Loading "Finding the page state where these occurrences appear…" then "Getting the page ready…" | GET /api/scans/{id}/pages/{pid}/inspect?state= |
| inspector | "This page cannot be shown" + API message or "Axcess could not show this page. The scan may still be running, the page may be from a sign-in scan, or the page may be outside the scan's scope." + "Back to page evidence" | Inspect error |
| inspector | Note "Saved copy (server code N)" / "Live page" / "Could not load the live page" | Normal |
| inspector | "The scan did not save this page state" + error + instructions | render.ok false, source "state" |
| inspector | "This page could not be shown again" + error | render.ok false, other |
| inspector | Page state select "At page load (N here)" / "After clicking …" with missing and issue-not-here chips; "Loading this page state. The previous one stays on screen until it loads." | ?state=<key> |
| inspector | Tabs "Page view" / "HTML view" | ?view=dom (HTML), ?view=page |
| inspector | Element stepper (previous/next + counts); "Hide highlights"/"Show highlights"; help tip "What do the highlights mean"; "Highlighting…" | ?issue=, ?selector=, ?snippet= |
| inspector | "Show at full width" | issue key responsive-reflow-overflow, responsive-text-clipped, or responsive-text-spacing-clipped |
| inspector | Document notes: lookup failure "Axcess could not look up the links to this document. Reload the page to try again."; no saved copy; "Axcess could not find the link to “name” in this copy. The page may have changed since the scan."; another link only after pressing X | ?file=<fileId> |
| inspector | "Axcess could not find the flagged element in this copy…"; "Axcess could not save all of this page's styles."; empty "This page state has no saved copy to show." / "This page could not be shown." | Data variety |
| inspector | HTML view: "Page code (DOM), as the browser built it", marked-element counts, "Cut short: only the first 2,000,000 characters are shown.", "No page code was saved." | ?view=dom |
| inspector | Side disclosures: "Issue guidance" (needs ?issue=), "Scan evidence" (N occurrences, "+ N more occurrence(s) in this page state."), "AI analysis assistant" (suggest area or blocked note; AI not removed), "Manual review", "Element information" | Highlights on and a current element |
| inspector, manual review | "Checked by a person: <decision> (Not saved yet)"; "Issue notes: … / None yet"; "Saved." / "Saved. Email addresses, phone numbers or sign-in tokens were removed from the notes."; button "Review this element" opens dialog "Review this element" (radios "Checked by a person", "Issue notes" textarea up to 2,000 chars, suggested note "Suggested from the scan. Read and edit it before you save.", "Save review" / "Saving review…", "Close without saving"); error "Axcess could not save your review. <reason> Your changes are still here. Try again." | POST/PUT /api/scans/{id}/pages/{pid}/review |
| inspector, repeats | "Mark N element(s) not checked yet as a repeat(s)" / "Undo N repeat(s)"; hint "Report one element first. Then you can mark the rest as repeats in one press."; failures "Axcess could not mark them as repeats. … Try again." / "…take them back…" | Several matching elements |
| /scans/:id/images | Header "Images" + help tip; numbers "Images found" + non-zero verdict counts; group tabs "Images with text" / "Images without alt text" / "Images with alt text" (with counts) | ?group=with_text (default) / missing_alt / with_alt |
| images | "Loading images…"; error "The images could not be loaded. <msg>" | GET /api/scans/{id}/images?group=&verdict=&q=&limit=&offset= |
| images | "N images. The ones that need alt text come first." | Normal |
| images | Filter "Filter images" (Alt text verdict with counts), "Search images" | ?verdict=needs_alt / needs_better / not_checked / good (Needs alt text, Needs better alt text, Needs a person to check, Good alt text); ?q=; ?page= (25 per page) |
| images | "No images match. Clear the filter or shorten your search." | No result |
| images | "Download images and sheet (ZIP)" ("Preparing images and sheet (ZIP)…", error "The ZIP could not be downloaded.") | Only status completed |
| images | AI-off row note "The local AI check is off, so no alt text can be suggested here." with links "Turn on local AI" / "Set up local AI" / "Change AI features" and "Don’t show again" (then "Local AI check is off") | check_available false and aiOffNotice preference on |
| images | "Suggested alt text" cell: suggestion box; "Local AI check is off"; "Check by hand: the model cannot look at an image drawn in the page code (SVG)."; "Check alt text" (not_checked with alt) / "Suggest alt text"; pending "Checking…" with "Asking the local AI model about X. This can take a minute." then "Done: …"; inline error | POST /api/scans/{id}/images/{imageId}/alt-check |
| images | "None found" text; "Differs between pages: this is the worst one." | Data variety |
| /scans/:id/images/:imageId | Loading "Loading this image…" | GET /api/scans/{id}/images/{imageId} |
| image detail | "Image not found" + "Go to Images" (404); "This image could not load. Nothing in the saved report has changed. Reload the page to try again." | 404 / 500 |
| image detail | File name + "Open the image"; picture + "View larger image" (opens a viewer dialog), or "Text drawn in the page code (SVG). It has no picture of its own: open a page below to see it." | Normal / has_svg_text |
| image detail | Facts Text in the image, Current alt text, Alt text verdict, Suggested alt text (same states as the images list) | Normal |
| image detail | Table "Pages it appears on" (search, sort, paging, column "Alt text on this page"), empty "No scanned page shows this image." | Normal |
| /scans/:id/documents | Loading "Loading documents…"; 404 "Report not found"; "The list of documents could not load. Nothing in the saved report has changed. Reload the page to try again." | GET /api/scans/{id}/documents?limit=5000&offset=0 |
| documents | Numbers strip: Documents + each status | Only when recorded true |
| documents | Filter "Filter documents", search "Search documents", sort, "Back to recommended order", "N of M shown", "Showing the first N of M documents." (over 5000) | ?status=mostly_sure,not_sure,could_not_check; ?kind=pdf/word/excel/powerpoint/opendocument/rtf/google; ?hosted=this,other; ?created=<range>; ?q=; ?sort=; ?page= |
| documents | "This report did not look for documents. See why in “What was checked”, below this table." | recorded false |
| documents | "The scan found no links to documents on the pages it visited. That does not mean the site has none, because the list can miss files. See “What was checked”, below this table." | total 0 |
| documents | "No documents match. Clear a filter or shorten your search." / "No documents match these filters. Clear a filter to see more results." | Search / filters |
| /scans/:id/documents/:fileId | Loading "Loading this document…"; "Document not found" (404); "This document could not load. Nothing in the saved report has changed. Reload the page to try again." | — |
| document detail | File name; "Open the file" (only http/https); tiles Result, Type ("Has a form to fill in"), Hosted, Pages; preview | has_thumbnail: GET /api/scans/{id}/documents/{fileId}/thumbnail |
| document detail | "What Axcess found": for could_not_check a reason block; otherwise "Same file as <name>, at another address…", "checked as" note, help line for not_sure, "Machine checks" table (Problem found / Possible problem / No problem found) | Status variety |
| document detail | "Pages it appears on" with "How it appears" chips; "Checking which links are hidden…"; chip "N of M links are hidden when the page loads (causes). Screen readers can still read them" | GET /api/scans/{id}/documents/{fileId}/hidden-links?page=… |
| document detail | "No scanned page links to this document. The scan reached it another way, such as the site map." | No pages. Row link opens the inspector with ?file= |

## Round 4

| Route | State | How to make it |
|---|---|---|
| /scans/:id/compare | "Compare reports" + two side-by-side panels (stacked on narrow screens), each an iframe of /scans/N/issues in panel mode | Report with has_other_reports; ?compare_to=ID |
| compare | "Compare reports shows two reports side by side, so it cannot open inside one of its own panels." + "Open Compare reports in the whole window" | Open inside a panel |
| compare panel | Heading "Report #N" "scanned <date>", buttons "Go back" and "Close" (second panel only), select "Report" ("Report #N, <date>") + "Show this report" | GET /api/scans/{id}/history {site_url, total, scans[{id, started_at, finished_at, groups, occurrences}]} |
| compare panel | "Loading the list of reports…" / "The list of reports could not load. Try again later." | History slow or failing |
| compare panel | "Report #N is already in the other panel. Choose a different report." | Pick the report already in the other panel |
| compare, no compare_to | "Choose a report to compare with" + links ("Report #N", "Scanned <date>. K issue types, M occurrences") | No ?compare_to |
| compare, no compare_to | "Nothing to compare with yet" + "This site has one report so far. Scan the site again after you fix issues, then compare the two reports here." | History has one report |
| compare | "See what changed between these reports" | Both ids are in the history |
| /compare/changes | "What changed", "What do these terms mean?" opens the dialog "What these terms mean" (X closes) | GET /api/scans/{id}/comparison?compare_to=&page_size=… |
| changes | "Loading comparison…"; error card (message or "The comparison could not load. Try again later.") + "Return to issues" | Slow / failing |
| changes | Trend card "Trend over time": "Loading trend…"; "The trend could not load. Try again later. The comparison below still works."; "This site has one report so far. The trend appears after you scan the site again."; else chart with measure toggle, clickable points (details with close button), "Show as data table"/"Hide data table" | GET /api/scans/{id}/history |
| changes | "Nothing earlier to compare with — This is the first report of this site. Scan the site again after you fix issues, then compare the two here." (+ "To compare a later scan with this one, choose it in the trend above.") | baseline null |
| changes | "Comparing this report with report #B", "N reports of this site so far", "Same site, same settings." or "Same site, but N scan setting(s) differ.", link "Compare with the previous report (Report #P) instead", warning "The checks or pages were different in these two scans…" | Baseline exists |
| changes | Filter buttons New / No longer found / Still found with counts; "Search issues"; "Filter issues" (Change); sort; paging; "No issue types match. Clear the filters to see them all."; "Showing the first N of M issue types." | ?change=new/resolved/remaining; ?q=; ?sort=; ?page= |
| changes | Closed "What was checked in each report": "No differences between the scans" / "N difference(s) between the scans", list of differences, table "What each check covered" (before/after, "Differs" tag, "Not selected", "Not recorded", "Tried on x of y pages", "Ran on all N pages", "Partly ran on x of y pages"), shared notes | Open |
| /coverage ("What Axcess checks") | Header "Coverage" + tabs "What Axcess checks" / "What Axcess found" | — |
| coverage, checks | "Loading what Axcess checks"; "Axcess could not load what it checks: <msg>" | GET /api/coverage/checks?version= |
| checks | Summary "Of N WCAG x criteria, Axcess checks …"; select "WCAG version" ("WCAG 2.1 (what scans use)"); type tiles (automated, partial, ai-assisted, manual, not needed) with "✓ Showing only these"; "Showing X of Y: <type>" / "Showing all N criteria" + "Show all criteria"; search "Find a criterion" | ?version=2.1|2.2; ?type=<method>; ?q= |
| checks | Criterion grid (dimmed squares outside the filter); selected panel "Showing <sc> <name>" with link, chips, found counts (GET /api/coverage/found), "WCAG 2.2 removed this criterion…" (4.1.1), "Details for developers" (with "No APG page covers this criterion…") | ?criterion=<sc> (also the palette's WCAG results) |
| checks | Below: StudyCard (+ "Numbers for each criterion"), CommonProblems, HowAxcessTests | Scroll |
| /coverage/found | "Counting your reports"; "Axcess could not count your reports: <msg>" + "Count all completed reports" | GET /api/coverage/found?scan_id= |
| found | "No completed reports yet" + "Start a new scan" | scans_completed 0 |
| found | Select "Reports to count" ("All completed reports (N)" or "(the N most recent)", "Report #N · host · date"); "Counting N completed reports: X occurrences. Left out: …" | ?report=ID |
| found | "1. Which check found each occurrence" ("Exact count"; "Found nothing: …"); "Rule check (axe)" breakdown, select "Group by" (Kind of problem / rule / WCAG criterion / Rule only), "Open every group"/"Close every group" + per-group toggles | Data present |
| found | "2. Estimated share of all issues" ("Estimate"; percentage or "Not enough data for an estimate yet" + minimum sample); "3. Criteria that failed a manual review" ("No criteria marked as failed yet" or a table of reports) | Data variety |
| /settings | Title "Settings", "Reset to defaults" shows "Settings reset to defaults." (also PUT /api/program-access to turn sign-in access off if it was on) | Press it |
| settings | "Quick presets": Low vision, Motor / tremor, Reading / focus, Screen reader; messages "<Preset> preset applied." / "<Preset> preset turned off. Its settings are back to their defaults." | Press a preset twice |
| settings | "AI features" card with AI status and "Set up AI features" (nothing downloaded) / "Change AI features" | GET /api/ai/plan succeeds; card absent if it fails |
| settings | Radio sections: Appearance, Contrast and color, Reading, Focus and buttons, Screen readers, Keyboard, Time and safety, Motion, Workspace | Change any option (includes shortcuts, confirm delete, rows per page, message timing, sidebar) |
| settings | "Command and AI agents": "Reports made with a sign-in" Don’t allow / Allow; "Your choice was not saved. Try again."; "Axcess could not read this setting. Reload the page to try again." | GET/PUT /api/program-access {sign_in_reports} |
| /settings/ai | "Loading AI settings…" | GET /api/ai/plan |
| settings/ai | 404: "This page is part of the Axcess desktop app. On a shared server, the administrator sets up AI features. See docs/ai-suggestions.md."; other: "AI settings could not be loaded. Refresh the page to try again." | Plan 404 / 500 |
| settings/ai, set up | AI status heading; "Turn AI off"/"Turn AI on" (PUT /api/ai/preferences {enabled}): "Saving AI settings…", "AI is on. Scan checks still need your choice for each scan.", "AI is off. Downloaded models and saved results are kept.", or error | Press button |
| settings/ai | Checkbox "Run AI on the graphics card only": "Saving. If AI is running, it restarts, which can take a minute…", "Saved. …", error | Only when a GPU build exists and AI is private |
| settings/ai | Limits/privacy card; models card: collapsed "Change the AI models" (open when an install is running, paused or failed; open by default when not set up) | Plan with current set / not set |
| settings/ai | Radios Small / Standard / Large with recommended, current, refused markers + hardware sentence; "Model names and licences"; "Or use a model file you have" | Plan tiers |
| settings/ai | "This computer has less memory than even the smallest size is for…" / "…less free disk space…" | No tier recommended |
| settings/ai | Download area: progress + "Pause download"; "AI setup stopped: …" + "Try the download again"; "Download paused…" + "Resume download"; "<Size> is for computers with N GB of memory or more, and this computer has …. Choose a smaller size."; "<Size> is set up on this computer. Nothing to download."; "Download <Size> and turn AI on" / "and switch to it" (disabled if the program is unavailable); "Axcess has no private AI program for this kind of computer. AI stays off. Saved results still work." | GET /api/ai/install {state idle/running/paused/failed/done, tier, step, done_bytes, total_bytes, error}; POST /api/ai/install {tier}; DELETE /api/ai/install pauses |
| settings/ai | Messages "Download started.", "Download paused. What is already downloaded is kept.", "Setup finished. AI is on.", step labels, errors | Actions above |
| settings/ai | "Remove AI features" in-page confirm: "This turns AI features off and deletes the AI files Axcess downloaded." (or "…off in Axcess. The models stay in your own Ollama…") + "Reports are not changed."; "Yes, remove AI features" / "Keep them"; "AI features removed." / "AI features could not be removed. Try again."; AI becomes "not set up" | DELETE /api/ai |
| settings/ai, my model | .gguf picker with copy progress ("Copying the model file", "Copying the image add-on file"); sampling fields (temperature, top-p, top-k, min-p, presence penalty, repeat penalty) with ranges; "Nothing was started. Fix the field marked below."; list "Models copied before" with "Use <name>"; errors "Your model could not start. Try again, or choose one of the sizes." / "The file could not be copied. Check that it is on this computer and try again." | PUT /api/ai/my-models, POST /api/ai/my-models/use |
| settings/ai | "Back to Settings" link | Always |
| /welcome/ai | "Choose whether to use AI features", buttons "Set up AI features" (saves AI off with a recorded choice, then goes to /settings/ai) and "Continue without AI" (goes to /scans); "Saving your choice…"; error message or "Your choice could not be saved." | PUT /api/ai/preferences {enabled:false}; gate sends here when GET /api/ai/preferences returns choice_recorded false |
| /about | Static: title, "At a glance" chips (version shows "Desktop preview <version>" in the desktop build), "Learn more" link list. No API | — |
| * (not found) | "Page not found — There is no page at <path>. Check the address, or choose a page from the menu. You can also go to the reports." | /app/anything-else |
| Export menu (Issues "Export report"; not a route) | Panel "Export Report #N": facts "N pages · M issue types", checkbox "Remove private details (redact)", files Issue types with fixes (Excel), ITS technical review (Excel), Written report (Markdown), Fix brief for a coding agent (Markdown, also "copy"), Occurrence list (CSV), All report data (JSON), each with size and a draft/redacted filename; scope note ("Every file except the fix brief and the ITS technical review includes every issue type and every status…" or the filtered variant "…not only the N your filters show"); redaction-limits text | GET /api/scans/{id}/exports?redact=true {formats[{format, filename, size_bytes}], draft, redacted} |
| Export menu | Options loading / error; "Preparing…" spinner; "Downloading <file>, a redacted copy, X KB"; "Axcess could not download “label”. <msg>" / "The Axcess server did not respond. Check that it is still running."; "Copying the fix brief…", "copied", "Your browser did not let Axcess use the clipboard. Download the file instead." | GET /api/scans/{id}/export/{format}; protected reports use POST /api/protected-scans/{id}/exports/redacted |
| Export menu | Panel hangs left or right depending on room; closes on outside click or Esc | — |
| Delete | In Issues ("Delete this report") and the Reports table: see those rows | — |
| /scans/:id/protected (title "Sign-in scan"; not gated; only ProtectedCompanion read, partly) | "Loading…" while identity checks; red card "This sign-in scan number is not valid. Check the address, or open the report from Reports." | Non-numeric or zero id |
| protected | Steps card "How a sign-in scan works": Choose what to scan, Open browser, Sign in yourself, Scan, Review report (current highlighted, earlier ones ticked) | Normal |
| protected | Status headings with detail: "Waiting for sign-in" (create a one-time pairing code, pair the helper app, then sign in yourself in the browser window); "Sign-in needed" (last sign-in ended; Axcess did not sign in again for you); "Sign-in scan running" (helper scanning only approved pages); "Sign-in scan complete" (review behind access controls); "Sign-in scan failed"; "Sign-in scan stopped" | GET /api/protected-scans/{id} protection_status awaiting_authentication, authentication_required, running, completed, failed, interrupted; polled every 2s in the first three states |
| protected | Message "Pairing code created. It appears below, only in this browser tab." (certificate-fingerprint field, create-code action) ; "Helper app paired. Whenever you need to sign in again, run the command below again. This command is not secret."; "The one-time pairing code expired. Axcess removed it from this browser tab." | POST /api/protected-scans/{id}/agent-enrollments; GET /api/protected-scans/{id}/companion; hiding the tab or leaving the page clears the code |
| protected | "The helper app is already running." / "Ready for you to sign in. Run the helper app command on your computer. Axcess never opens the browser from the server." | POST /api/protected-scans/{id}/companion-start |
| protected | "Sign-in scan stopped. The helper app can no longer get pages to check or send results." | POST /api/protected-scans/{id}/stop |
| protected | "Redacted summary downloaded. Axcess did not keep a copy on the server. Handle the file according to its data classification." | Redacted download |
| protected | Red action error (text of the failed call) | Any of the POSTs above fails |
| /scans/:id/protected/issues ("Sign-in scan issues") and /protected/manual-checks ("Manual checks for the sign-in scan") | Not read in detail (ProtectedIssueIndex, ProtectedManualChecks). Linked from buttons on the sign-in scan page; each has a back button "Sign-in scan #N". Data: GET /api/protected-scans/{id}/issue-index and /manual-checks | NOT VERIFIED: loading, empty and error states inferred, check them by eye |

## What was not read

- Read in full or near full: App.tsx, AppShell, palette, shortcuts, gates, AiStatus, Scans, NewScan and its components, ScanDetail, every Round 2 and 3 route, Compare, Changes, Coverage, Settings, AI settings, Welcome, About, Export, Delete.
- Only the first ~330 lines of the protected sign-in scan page (ProtectedCompanion, 1046 lines) were read, so its later states (the conditional cards and buttons shown per status) are likely incomplete. ProtectedManualChecks and ProtectedIssueIndex were not read.
- Nothing was run; all triggers come from code and the API types in api/client.ts and api/types.ts.
