# Listening to Axcess with Orca: findings

## Where this stands

The place to start again if the work stopped. Kept up to date at each step.

- **Doing now:** round 1 (step 4), on the branch `screen-reader-pass`.
- **Done:** steps 1 and 2 (the hidden desktop and the script work). The
  recordings of round 1 before any fix are in `build/screen_reader/before-*`.
- **Next, in this order:**
  1. Correct the two step files that stopped early (`1-reports`: the page
     number, `1-running`: "Pause live updates") and record those parts again
     on the old build, **before** `make frontend-build`.
  2. Look at each screenshot, note what it shows, then read the words.
  3. Make the fixes F1 to F9 below, with tests (not run) and a commit each.
  4. `make frontend-build`, then `scripts/screen_reader/round.sh after-1 1`.
  5. Fill in the tables here, update the plan's status table, and stop.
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
