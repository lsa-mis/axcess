# Scans that wait in line

Status: built on `continue-missed-work`, 2026-12-19. Tested 2026-12-21:
`tests/unit/test_scan_queue.py` and `tests/ui/test_scan_queue_routes.py`
pass, with the unit suite and `tests/ui/test_routes.py`. The line is kept
when Axcess quits since 2026-12-22 ("Keeping the line when Axcess quits",
below): built, its tests written and not run yet.

## The request

Axcess runs one scan at a time. Until 2026-12-19, starting a second scan
while one ran was refused: "A scan is already running." The developer asked
for the second scan to wait in line instead, shown on Reports as a bar like
the running scan's, and for the best design to be worked out first: what
each page should show.

## What the research says

These are the patterns and principles the design rests on. The sources are
paraphrased, not quoted.

| Source | What it says | What we took from it |
| --- | --- | --- |
| Nielsen Norman Group, "Visibility of System Status" (https://www.nngroup.com/articles/visibility-system-status/) | Keep people told what is happening, in time, through clear feedback. | Say the scan is waiting when it is added, where it stands in line, and what it waits for. Never let a waiting scan look like a running one. |
| Nielsen Norman Group, "User Control and Freedom" (https://www.nngroup.com/articles/user-control-and-freedom/) | Give people a clear way out of an action they did not mean, without a long detour. | A waiting scan can be cancelled before it starts, from the bar that shows it. |
| Job lines in tools people know: print queues, download managers, CI runners such as GitHub Actions ("Queued" before "In progress") | A waiting job is listed in order with the running one, labelled as waiting, with no progress bar, and can be cancelled. Reordering is rare and is often left out. | Bars under the running one, in start order; no progress bar; Cancel scan; no reordering. |
| WCAG 2.2 SC 1.4.1 Use of Color (Level A) | Colour must not be the only way to tell things apart. | The waiting bar says "Waiting to scan" in words; its ring is hollow and still, not only a different colour. |
| WCAG 2.2 SC 4.1.3 Status Messages (Level AA) | A status message can be heard without taking focus. | "Added to the line" and "Cancelled" are status messages; they also take focus, because the control pressed is gone. |
| WCAG 2.2 SC 3.2.4 Consistent Identification (Level AA); W3C COGA, "Making Content Usable" (https://www.w3.org/TR/coga-usable/) | The same thing is named and shown the same way everywhere; one way to do one thing. | One set of words (`lib/scanQueue.ts`) on every screen; the waiting bar is the running bar's card. |
| WCAG 2.2 SC 3.3.2 Labels or Instructions (Level A) | Say what a control will do before it is used. | New scan and Continue scan say, beside the start button and as its description, that the scan will wait. |
| docs/plain-language.md rule 12 | Never drop a limit or a safety fact. | Wherever waiting scans are added or listed, say what quitting Axcess does to them (since 2026-12-22: kept, except a scan with a password in its start address). |

## The decisions

### Where the line lives: its own table, not a scan status

A waiting scan is not a `scans` row with a new "queued" status:

- A waiting scan gets its report number when it starts, like every scan.
  `scans.status` keeps its four values, so every screen, export and command
  that reads it means what it meant (AGENTS.md, implementation rule 5).
  The status column's CHECK constraint would also need the scans table
  rebuilt.
- A start address's `user:password@` never reaches SQLite (review M5).

Until 2026-12-22 the line lived in the server's memory, and quitting
Axcess forgot it. Since then it is kept in its own table (see "Keeping the
line when Axcess quits").

### Keeping the line when Axcess quits

The developer asked on 2026-12-22 for Axcess to remember its waiting scans
and start them when it opens again. This reverses an earlier rejection
(see "What was rejected").

- **Where.** Table `waiting_scans` (migration 0056,
  `src/audit/db/waiting_scans.py`), one row per waiting scan, in start
  order. Its numbers are never reused (`AUTOINCREMENT`), so a number read
  before a restart cannot cancel another scan after it.
- **What a row holds.** The person's choices, not the scan's settings: New
  scan's form and a wildcard address's start, or Continue scan's choices.
  The settings are built from them when the scan's turn comes, with the
  server's settings of that moment, as a scan started at once is built. So
  a scan that waited across a restart uses this launch's AI service, and a
  waiting scan starts the same way whether or not Axcess restarted in
  between. Continue scan's route and a waiting Continue scan share one
  builder (`_continue_config` in `server.py`).
- **No passwords.** A start address's user name and password, in New scan
  or given again to Continue scan, stay in the server's memory only. Such a
  scan cannot start after a quit, so Axcess deletes it when it quits, and
  again when it opens in case the last quit did not get that far. Its bar
  says so: "If you quit Axcess before this scan starts, Axcess forgets it,
  because it never saves the password in a start address." The API marks
  it `kept_if_axcess_quits: false`.
- **When Axcess opens.** The first waiting scan starts at once, as it would
  have when the scan before it ended. The rest follow one at a time.
- **The scan running at the quit.** It stops, as before, and its report is
  left "Not finished". It is not put back in line, and does not start by
  itself: Continue scan carries it on when the person asks (the developer's
  choice, 2026-12-22, keeping the 2026-11-20 rule in
  `audit.web.continuing`). So the waiting scans go ahead of it. Reports
  says so under the line while a scan runs.
- **Two Axcess windows on one data folder** (not supported, but possible):
  a scan is taken out of the line in one statement, so only one of them can
  start it.
- **A database without migration 0056.** No scan can wait; a second scan is
  refused as before the line ("A scan is already running.").
- **Deleting a report** deletes its waiting Continue scan with it (the
  table's foreign key, `ON DELETE CASCADE`).

### Which scans wait

New scan, Continue scan and "Scan again with faster settings" wait. A scan
that uses a sign-in does not: a sign-in scan, or "Sign in to Google for
Google files". Its sign-in waits in a window for the person, so it is
refused as before, and the refusal now says it does not wait in line.

Rules of the line:

- Order: first in, first out. Up to 10 waiting (`MAX_WAITING`).
- The next one starts when the running scan ends, however it ends:
  finished, stopped, failed. Stop scan's question says so when one waits.
- A Continue scan is checked again and prepared at its turn. Until then its
  report is untouched. A report can wait to continue only once. Deleting a
  report cancels its waiting Continue scan.
- A mistake in the form is refused at once, not at the scan's turn: the
  line is the last check.
- The `axcess` command and agents see and cancel the line too
  (`scan waiting`, `scan cancel-waiting`). A scan whose report will count
  as made with a sign-in is hidden from them until the person allows it.

### What each page shows

| Page | While a scan runs or waits |
| --- | --- |
| New scan | Over Start scan, and as its description: "A scan of X is running. This scan will wait in line and start by itself when that one ends. If you quit Axcess, it keeps the scans that are waiting and starts them when you open it again." With a password in the start address, that quitting forgets this scan instead. With others waiting, "and 2 more are waiting … after them". With 10 waiting, that it is the most, and to cancel one on Reports. For a sign-in scan, or Google sign-in on, that it does not wait. Start scan keeps its name (see below). After Start: Reports. |
| Reports | The running scan's bar, then one bar per waiting scan, in order: "Waiting to scan **site** · starts next" or "· number 2 in line"; "Waiting to continue **site** (report #12)" for Continue scan. Each has Cancel scan, which asks first. A bar whose start address has a password says that quitting forgets it. Under them: they start one at a time, in this order, and quitting keeps them and starts them when Axcess opens again; while a scan runs, that the running scan stops at a quit and does not start again by itself, and Continue scan can check the pages it did not get to. Arriving from a form that added one, a status message says so and takes focus; it is worked out from the line, so it never claims a scan is waiting after it started. |
| A running scan's page | Under Time left: "Next scan: site, then 2 more. It starts when this scan ends." with a link to the waiting scans on Reports. Stop scan's question adds that the next waiting scan starts then. |
| Continue scan dialog | The same sentence as New scan, over its buttons and as Continue scan's description. For a report whose start address had a password (given again in the dialog), that quitting forgets this scan. After Continue scan: the dialog closes and Reports opens. |
| A failed scan's page ("Scan again with faster settings") | Like New scan: when it waits, Reports opens. |

### What was rejected

- **A "queued" scan status and row.** See "Where the line lives".
- **Renaming Start scan to "Add to the line" while busy.** The server
  decides when Start is pressed. A scan that ends in between makes that
  label wrong; "Start scan" is true either way, now or by itself later. The
  sentence over the button says which.
- **Staying on New scan after adding**, to add another quickly. Every other
  start leaves the form for the place the scan shows, and the developer
  asked for the line on Reports.
- **Moving a scan up or down the line.** Two more controls on every bar for
  a short list that is rarely reordered. Cancel and start again does it.
- **Letting sign-in scans wait.** A signed-in session can end while it
  waits, and the sign-in window waits for a person.
- **Keeping the line across restarts** (rejected 2026-12-19, reversed by
  the developer on 2026-12-22). The reasons were that it would start scans
  nobody is watching, and would have to store what the line kept in memory
  only. The developer wants the scans to start, and the line now stores
  choices and never a password (see "Keeping the line when Axcess quits").
- **Putting the scan that was running back in line at a quit** (2026-12-22).
  The developer chose to leave it "Not finished", for Continue scan.

## Code

- `src/audit/web/scan_queue.py`: the line, its views, its limit, the
  passwords it holds in memory, and `config_for` (a waiting New scan's
  settings from its choices).
- `src/audit/db/waiting_scans.py` and migration 0056: the stored line.
- `src/audit/web/server.py`: `_launch` starts every scan and starts the next
  waiting one when it ends (`_start_next_waiting`);
  `_start_kept_waiting_scans` starts the first one when Axcess opens;
  `_add_waiting`; `_continue_config`; `GET /api/scan-queue`;
  `POST /api/scan-queue/{id}/cancel`; quitting closes the line before it
  stops the running scan.
- `src/audit/actions/`: `scan waiting`, `scan cancel-waiting`, and the
  waiting answer of `scan start` and `scan continue`.
- Frontend: `hooks/useScanQueue.ts`, `lib/scanQueue.ts`,
  `components/RunningScanNotice.tsx` (the Reports bars),
  `components/newScan/SubmitBar.tsx`, `components/ContinueScanButton.tsx`,
  `components/ScanProgress.tsx`, `routes/ScanDetail.tsx`.
- Tests: `tests/unit/test_scan_queue.py`, `tests/ui/test_scan_queue_routes.py`,
  and new cases in `tests/ui/test_reports_table.py`,
  `tests/ui/test_new_scan_form.py`, `tests/unit/test_actions.py`.
