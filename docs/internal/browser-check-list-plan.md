# One list of browser checks: plan

Drafted 2026-12-25 from the code of the `detector-logic` branch (8c08b718), and
built the same day on the `browser-check-list` branch. **Status: built, not
merged. Its tests are written but have not been run.** The table at the end has
the status of each step. How to add a check now is in
[Adding or tuning a check](adding-a-check.md).

The plan has two parts. Part one is how a check runs. Part two, added at the
developer's request, is everything the rest of Axcess says about a check: its
name, its words, how sure Axcess is, and its counts. "What was built" says where
the code differs from the plan.

## Part one: how a check runs

### Goal

Each browser check describes itself once: its name, when it is needed, and how
it runs on a loaded page and in a page state that a click opened. The crawler
goes through one list of these descriptions. A new check then needs no new
code in the page visit, in the page states, or in the saving of its results.

**A scan finds and reports the same as before.** Steps 1 to 5 change structure
only. Anything that would change a report is listed under "Decisions" and gets
its own commit.

### What is covered

| Part | In the list? | Why |
| --- | --- | --- |
| Page code, keyboard, focus, motion and reading order, zoom and layout, form errors | Yes | They are wired by hand in the same places today. |
| axe and Alfa | No | They run on every page and in every state, with no pre-check. Alfa finishes in the background. |
| Click-Through and site search | No | They open the states that the listed checks run in. |
| Image checks and AI language checks | No | They work on saved content, not in the open page. The AI language checks have a list already. |

Loading checks from outside packages is not planned. A check is part of
Axcess's own code: it acts in the pages a person scans, and its results stand in
reports under Axcess's name.

### Before: where one check was named

| Place | What is written by hand for each check |
| --- | --- |
| `crawler/js_fetcher.py` | An argument, a field, and an `if` block. The test for a page that loaded normally is written out 12 times in the file. |
| `crawler/fetcher.py` | 14 result fields for the six checks. |
| `analyzer/state_checks.py` | A field in `StateChecks`, a pre-check line in `_checks_for`, and a branch in `_run`. |
| `crawler/orchestrator.py` | `PageChecks`, `fetcher_kwargs`, `build_page_checks`, `_tracked_checks`, `_log_check_plan`, `_browser_checks_on`, `_STATE_TOTALS`, and one `_persist_...` function. |
| `protected/session.py` | An argument passed through by hand. |
| `protected/companion.py` | Builds its own three checks and reads their three result fields. |

### Design

#### The description

New file `src/audit/analyzer/browser_check.py`:

```python
class BrowserCheck(Protocol):
    key: str                      # "keyboard": the stored pipeline and log name
    on_page: PageStep             # BEFORE_CLICKS, AFTER_CLICKS or LAST
    in_state: StateStep | None    # WHILE_OPEN, OPENED_AGAIN, or None for never

    def needed(self, holds: Needs) -> bool: ...
    async def before_any(self, page: Page) -> Any: ...
    async def run(self, page: Page, visit: Visit) -> CheckResult: ...
```

- `Needs` is the pre-check's answer that `analyzer/revealed.py` gives today.
- `Visit` is what the crawler hands over: loaded page or opened state, the
  function that takes pictures, the function that opens the state again, and
  what `before_any` returned.
- `CheckResult` holds the findings, the parts that gave an answer (`motion`
  and `reading_order` are counted apart), pictures, and form counts.
- `before_any` is for the motion check. It must note what already plays before
  the keyboard check touches the page.

Each check's folder gets a small `check.py` that wraps its existing probe. The
probes and their `run` methods stay as they are, because about 20 test files
and the real-page sets call them directly.

#### The order

The order is written out in one file, `analyzer/browser_checks.py`, with the
reason beside it. It is not worked out from the descriptions.

| When | Checks, in order |
| --- | --- |
| Page loaded, before Click-Through | page code, keyboard, focus, motion and reading order |
| After Click-Through, on a fresh load if it opened a state | zoom and layout |
| Last, after the pictures and site search | form errors |
| In a state, while it is open | page code, motion |
| In a state, opened again | focus, keyboard, zoom and layout, form errors |

Keyboard and focus run in opposite orders on a page and in a state. The plan
keeps that. Changing it could change results.

### Steps

Each step is one commit, and Axcess works after each.

1. **Record what a scan gives today.** Write a script that scans local test
   pages with every check on and saves the result in a form that can be
   compared: each occurrence (rule, locator, code, the click that opened it,
   whether it has a picture), the page counts, and the `check.not_run` lines.
   Run it twice on unchanged code first. What differs between those two runs
   is noise, and must be known before anything is compared.
2. **Add the description, the six wrappers and the ordered list.** Nothing
   uses them yet.
3. **Page visit.** `JsFetcher` takes `checks=` in place of six arguments and
   loops over the list. `FetchResult` gets one `checks` field in place of 14.
   `session.py` and `companion.py` follow in the same commit. The helper app
   keeps its three checks.
4. **Page states.** `StateChecks` loops over the same list. Its six fields and
   the branches in `_run` go. The limits (10 states, 3 alike, 90 seconds) and
   the memory of clean states stay.
5. **Saving and lists of names.** One `_persist_check` replaces six functions.
   `_tracked_checks`, `_browser_checks_on` and the plain part of
   `_log_check_plan` read the list. The database's own functions stay.
6. **Guide and tests.** Shorten steps 3 and 4 of `adding-a-check.md`. Add a
   test that every listed check has a place in the order, a log name and a
   page count. Update the 8 test files that pass `..._probe=` arguments, and
   those that read the old result fields, without weakening what they assert.

After steps 3, 4 and 5, compare with the recording from step 1. Any difference
beyond the known noise is a fault to fix, not a new recording to accept.

## Part two: what a check says

### Goal

A check's folder holds everything that the rest of Axcess says about it. Before,
a new check also needed a migration, its own save function, a branch in
`issues.py`, cards in two shared files, and rows in the exports, Compare reports
and the app. One that was forgotten failed without a word: the form error check
was missing from the audit report's table and from the Product roadmap page.

### Decisions

1. **Two levels, a check and its rules.** One check has several rules, and they
   differ in how sure Axcess is and in the criterion they test. So the check says
   its name, its settings and its limits, and each rule its own group and words.
2. **The words are in a text file in the check's folder** (`report.yaml`), not in
   Python. People edit them, and the app and the exports read them without
   loading a browser.
3. **Two things stay in one shared place.** The running order, because each check
   leaves the page as the next one needs it. And the New scan form's layout,
   because what a switch asks and where it stands is the form's design.
4. **The database takes any check.** The code refuses a name that is not in the
   list, so the table does not have to.

## What was built

| File | What it holds |
| --- | --- |
| `src/audit/browser_checks.py` | The list of checks (`KEYS`), and the form of the two files below. It loads no browser code. |
| `src/audit/analyzer/browser_check.py` | The one form of a check that runs. |
| `src/audit/analyzer/page_checks.py` | The orders, with their reasons, and the loop over them. |
| `src/audit/analyzer/<key>/check.py` | One check, around its probe. |
| `src/audit/analyzer/<key>/check.json` | Its name and settings, read by the server and the app. |
| `src/audit/analyzer/<key>/report.yaml` | Its words, its rules and its cards. |
| `src/audit/db/migrations/0065_any_check.sql` | Any check name, and one table for every check's counts. |

It differs from the plan in part one in three ways. The list of checks and their
order are two files, so that a report can read the first without a browser. The
check is a base class, not a `Protocol`, so one that lacks a part does not start.
And parts one and two share commits, because `CheckResult` and the counts table
belong together.

### What a check still needs outside its folder

These are typed lines, so that the type checkers and the API know each name.
`tests/unit/test_browser_checks.py` fails for one that is missing.

- `KEYS`, `lib/browserChecks.ts`, the orders, and the order of the rows in
  "What was checked" (`_CHECKED_ORDER`).
- Its setting: `CrawlConfig`, `ScanFormSettings`, `LocalLoginScanRequest`,
  `scan_defaults.json`, the command's option, and the New scan form's files.

That test does not cover the words written by hand about WCAG coverage
(`wcag_coverage.yaml`, the Coverage page's "How it works"), the public site and
the docs. The guide lists them.

### What changed in reports

- A check that raises an error costs the page only that check. Before, it could
  cost the page the rest of its visit.
- The form error check is in the audit report's "Coverage and method" table and
  on the Product roadmap page. The rows there follow the order of `KEYS`.
- A hosted sign-in report says of the keyboard, zoom and layout, page code and
  form error checks that this kind of scan does not record which pages it
  checked.
- A report begun before a check kept counts, and continued after, says "not
  recorded" for it.
- A motion check result whose rule this version does not know shows its stored
  help text as its title. The other checks did this already.
- The old count columns on `scans` stay but are not written. An older Axcess that
  opens the database shows zeros for a new scan.

Nothing else changed: see "What was run".

### What was run

On local pages, 2026-12-25. No real website was visited, so this shows that
nothing changed, not how well a check works.

- The same scan with the old and the new code: the same occurrences, clicks,
  pictures, counts and log lines.
- Every word of the issue list, "What was checked" and the exports, with the
  occurrences unconfirmed and confirmed: the same, but for the list above.
- The real Axcess: every report screen, seven exports, and a scan's switches from
  New scan to the report. Hidden, shown and minimized windows, one worker and
  several, with tabs and the whole browser killed, stopped and continued.
- A scan stopped in the old version, opened and continued in the new one.
- Not run: the tests, a real sign-in, another operating system, a packaged app.

## What could go wrong, and how it is handled

| Risk | How the plan handles it |
| --- | --- |
| A page keeps at most 100 pictures, so a new order changes which occurrences get one. | The picture order stays written out: axe, keyboard, focus, page code, motion, zoom and layout, then Click-Through. Step 1 includes a page with more than 100. |
| The loaded page's pre-check counts hidden elements, and the state's does not. | Both rules stay. The loaded page must not start skipping hidden content that a key press can show. |
| A check skipped because there is nothing to check looks like one that failed. | `CheckResult` says which. The page counts as checked in the first case only. |
| The form check loads the page itself, under a stricter guard. | Its wrapper keeps its own guard. The loop does not add one. |
| Page addresses reach the log in a sign-in scan. | `Visit` carries the private setting, so a wrapper cannot leave it out. |

## Before it is merged

The gates in AGENTS.md and `make test`, when the developer asks for the merge.
`detector-logic` goes in first, or with it. Two other changes touch the same
files, and whichever is merged later has to be fitted to the other:

- `click-through-sends`: conflicts with `detector-logic` in 11 files,
  `js_fetcher.py` and `session.py` among them.
- Pull requests #175 (`js_fetcher.py`, `companion.py`) and #179
  (`js_fetcher.py`, `session.py`), open on 2026-12-25.

## Decided: a failed check does not count

Decided by the developer on 2026-12-25. A page counts as checked only when the
check gave an answer there. Before, a page where the keyboard, zoom and layout,
or page code check failed still counted, and so did one where the form error
check ran out of time. What a check found before it failed is kept.

Counts in new reports can be lower than in old ones. A new report stores
`counts_answers_version`, so Compare reports trusts its counts and still says
"tried" for an older one (`counted_tries_until` in a check's `check.json`). An
older report that is continued stays without the mark.

A second fault, that the motion check could log a page's address in a sign-in
scan, is fixed (4405194d).

## Status

| Step | Status |
| --- | --- |
| 1. Record what a scan gives today | done; the scripts were for this comparison only and are not kept |
| 2. Description, wrappers, ordered list | done (34a42e94) |
| 3. Page visit | done (34a42e94) |
| 4. Page states | done (34a42e94) |
| 5. Saving and lists of names | done (34a42e94), with the counts table |
| Part two: each check holds its words | done (59e1b12f) |
| Part two: the settings and the screens read the list | done (747eaa63) |
| 6. Guide and tests | done; the tests have not been run |
| A failed check does not count | done |
| A page goes on from the check it stopped at (see "In the middle of a page" in `architecture.md`) | done |
