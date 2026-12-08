# Listening to Axcess with Orca: findings

## Where this stands

The place to start again if the work stopped. Kept up to date at each step.

- **Doing now:** round 1 (step 4), on the branch `screen-reader-pass`.
- **Done:** steps 1 and 2 (the hidden desktop and the script work). The
  recordings of round 1 before any fix are in `build/screen_reader/before-*`.
- **In the working tree, not committed:** the source fixes for F1 to F5, F7 to
  F13 and F15, with their tests in `tests/ui/test_screen_reader_pass.py` and
  `tests/ui/test_reports_table.py`. All were heard working on this build in
  `after-2-*` and, for the frame, New scan, the running scan and a report as it
  opens, `after-3-*`. Tests have not been run.
- **Next, in this order:**
  1. `round.sh other-1 1 reports-other new-scan-other sign-in-other scan-other`
     plays the states of round 1 that the first eight parts did not make.
     Look at the pictures first, then the words; fix, replay.
  2. Commit each fix with its test (not run).
  3. Fill in the tables here, update the plan's status table, and stop.
- **Recordings:** `before-*` and `before2-*` are the old build. "Stopping a
  scan" and "Reports with page numbers" were not recorded on the old build.
  In `after-2-*` reading from the top ended early in three parts, because the
  script did not wait long enough; `after-3-*` has them whole.
- **Notes not in git:** `build/screen_reader/notes/` has what each screenshot
  showed (`looks.md`) and every page and state for all rounds (`states.txt`).
- **Leave alone:** the uncommitted changes in `tests/ui/test_axcess_actions.py`,
  `tests/unit/test_action_catalogue.py` and `tests/unit/test_actions.py` are
  the developer's.

## Faults found so far (round 1)

| No. | Where | Orca said (before) | Cause in our code | State |
| --- | --- | --- | --- | --- |
| F1 | Reports | "Checking access to sign-in scans…" again every 15 seconds | The message shows for every re-check | Open |
| F2 | Reports rows | "Show all 1 scan for http:/ / 127. 0. 0. 1:8795 1 scan" | `<wbr>` inside a button's name | Open |
| F3 | Moving to a page | Coverage: "main content", never the page's name | The focus move cuts off the "page loaded" message | Open |
| F4 | Search | After Down, typing "localhost" gave "Browse mode, No more large objects. …" and only "lo" was typed; focus lost on closing | Not built as a combobox; not a native dialog | Open |
| F5 | Closing Search or the shortcuts list | "Reports page loaded, Sorted by Scanned, newest first., Sidebar shown" | Old messages stay on the page | Open |
| F6 | Side menu button | "Collapse navigation sidebar, expanded button, Meta+B Ctrl+B, Collapse sidebar (⌘/Ctrl+B)" | Name and title say the same thing in different words | Open |
| F7 | New scan, the sign-in checkbox | About 60 words of help as its name, then again as its description | The label wraps the help | Open |
| F8 | New scan | Two links said "Current page" | `aria-current` on the action and the section | Open |
| F9 | Shortcuts list | "Search everything⌘/Ctrl + KShow or hide the sidebar…" in one run | To be checked | Open |
| F10 | New scan tabs | Right on "Public website": "Site with a sign-in…, page tab, form, …, Website address to scan after you sign in, entry". Focus left the tabs | The new tab's form takes focus as it appears | Fixed in the code, not heard |
| F11 | New scan address | "invalid entry" while typing an address without https:// | `type="url"` and no `aria-invalid` | Fixed in the code, not heard |
| F12 | A running scan | After "Pause live updates": "42% checked: 3 of 7 pages found so far." while reading, then the page left for the report | The report gate fetched the scan again every 15 seconds | Fixed in the code, not heard |
| F13 | A running scan, details open | "Checking for new scan activity… On. This page checks every 2 seconds." again and again | A live region that changes every 2 seconds | Fixed in the code, not heard |
| F15 | Reports, Delete | After a report was deleted: "Reports · Axcess, document web". Focus on nothing | No message, no focus move | Fixed in the code, not heard |

Kept for the round's questions: the address help read again at each pause
while typing (a test and a comment fix the scope line as a description); the
"You cancelled the sign-in" notice said twice (a comment fixes it as focused
and live); "Scan not found" with no heading; the side menu button's tooltip
words (F6); dates on hover; "1 scan" said twice in each site's row.
