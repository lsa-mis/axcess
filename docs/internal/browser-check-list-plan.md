# One list of browser checks: plan

Drafted 2026-12-25 from the code of the `detector-logic` branch (8c08b718).
Status: a plan. No code has been changed for it. The table at the end keeps
the status of each step.

## Goal

Each browser check describes itself once: its name, when it is needed, and how
it runs on a loaded page and in a page state that a click opened. The crawler
goes through one list of these descriptions. A new check then needs no new
code in the page visit, in the page states, or in the saving of its results.

**A scan finds and reports the same as before.** Steps 1 to 5 change structure
only. Anything that would change a report is listed under "Decisions" and gets
its own commit.

## What is covered

| Part | In the list? | Why |
| --- | --- | --- |
| Page code, keyboard, focus, motion and reading order, zoom and layout, form errors | Yes | They are wired by hand in the same places today. |
| axe and Alfa | No | They run on every page and in every state, with no pre-check. Alfa finishes in the background. |
| Click-Through and site search | No | They open the states that the listed checks run in. |
| Image checks and AI language checks | No | They work on saved content, not in the open page. The AI language checks have a list already. |

Also left alone: the database, the New scan form, the issue list, the exports,
and all wording. Loading checks from outside packages is not planned.

## Today: where one check is named

| Place | What is written by hand for each check |
| --- | --- |
| `crawler/js_fetcher.py` | An argument, a field, and an `if` block. The test for a page that loaded normally is written out 12 times in the file. |
| `crawler/fetcher.py` | 14 result fields for the six checks. |
| `analyzer/state_checks.py` | A field in `StateChecks`, a pre-check line in `_checks_for`, and a branch in `_run`. |
| `crawler/orchestrator.py` | `PageChecks`, `fetcher_kwargs`, `build_page_checks`, `_tracked_checks`, `_log_check_plan`, `_browser_checks_on`, `_STATE_TOTALS`, and one `_persist_...` function. |
| `protected/session.py` | An argument passed through by hand. |
| `protected/companion.py` | Builds its own three checks and reads their three result fields. |

## Design

### The description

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

### The order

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

## Steps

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

## What could go wrong

| Risk | How the plan handles it |
| --- | --- |
| A page keeps at most 100 pictures, so a new order changes which occurrences get one. | The picture order stays written out: axe, keyboard, focus, page code, motion, zoom and layout, then Click-Through. Step 1 includes a page with more than 100. |
| The loaded page's pre-check counts hidden elements, and the state's does not. | Both rules stay. The loaded page must not start skipping hidden content that a key press can show. |
| A check skipped because there is nothing to check looks like one that failed. | `CheckResult` says which. The page counts as checked in the first case only. |
| The form check loads the page itself, under a stricter guard. | Its wrapper keeps its own guard. The loop does not add one. |
| Page addresses reach the log in a sign-in scan. | `Visit` carries the private setting, so a wrapper cannot leave it out. |

## Before it is finished

- `make lint` and `make typecheck` after each step.
- The real Axcess, as AGENTS.md asks: a hidden, a shown and a minimized window,
  one worker and several, a killed tab during a page state, stop and continue.
- Tests only when a merge is asked for: the gates, and `make test`.
- Real websites are not needed to show that nothing changed. They would need
  the developer's approval.

## When to start

After `detector-logic` is merged. Two other changes touch the same files, and
merging them first avoids doing this work twice:

- `click-through-sends`: conflicts with `detector-logic` in 11 files,
  `js_fetcher.py` and `session.py` among them.
- Pull requests #175 (`js_fetcher.py`, `companion.py`) and #179
  (`js_fetcher.py`, `session.py`), open on 2026-12-25.

## Decisions for the developer

Both faults were found by reading the code for this plan. Neither has been
reproduced in a scan. Both are left out of steps 1 to 5.

1. **A failed check can count as done.** When the keyboard, zoom and layout,
   or page code check fails on a page, the log says so, but the report still
   counts the page as checked. Focus and motion do not do this. Proposed: count
   a page only when the check gave an answer, in a commit after step 5. Counts
   in new reports can then be lower than in old ones.
2. **The motion check can log a page's address in a sign-in scan.** When it
   fails on a loaded page, it logs the address, which the other checks leave
   out (`VisualProbe.run`; `build_page_checks` does not tell it the scan is
   private). Proposed: a small fix of its own now, without waiting for this
   plan.

## Status

| Step | Status |
| --- | --- |
| 1. Record what a scan gives today | not started |
| 2. Description, wrappers, ordered list | not started |
| 3. Page visit | not started |
| 4. Page states | not started |
| 5. Saving and lists of names | not started |
| 6. Guide and tests | not started |
