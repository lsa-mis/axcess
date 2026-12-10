# Listening to Axcess with Orca: findings

The results of [the plan](screen-reader-pass-plan.md). The list of every page
and state, and how to make each one, is in
[screen-reader-pass-states.md](screen-reader-pass-states.md).

Read these limits first:

- The listener was an AI agent reading the text Orca sent to its speech
  engine. This does not show that Axcess is easy to use with a screen reader,
  and it does not show that Axcess meets WCAG.
- Only Orca 51.2 with Playwright's Chromium was tried. Not NVDA, JAWS,
  Narrator, VoiceOver or braille.

## Where this stands

The place to start again if the work stopped.

- **Done (2026-12-08):** steps 1 to 5 of the plan, on the branch
  `screen-reader-pass`. Rounds 1 and 2 are listened to, fixed and heard again.
  Round 1's questions are answered, built and heard.
- **Done (2026-12-09):** round 2's ten questions, answered "as recommended",
  built and heard. Round 3 (step 6): listened to on the old build, 11 faults
  fixed (F33 to F43) and heard again on the fixed build. 770 controls found,
  770 heard.
- **Done (2026-12-09):** round 3's six questions, answered "all as
  recommended", built and heard (`after-r3q-answers`). Question 3 did not
  hold: the number is still cut at 320 px (see there).
- **Done (2026-12-09):** round 4 (step 7): listened to on the old build,
  19 faults fixed (F44 to F62) and heard again on the fixed build, except
  F62, which was found on the fixed build, fixed and heard again
  (`after3-r4-states`). 639
  controls found, 639 heard. Seven questions for the developer ("Round 4's
  questions").
- **Done (2026-12-09):** the desktop window (step 7): round 1's frame and
  round 2's report screens played in it. 767 controls found, 767 heard.
  One fault (F63), fixed and heard again. The script needed three fixes to
  start the window, size it and keep Orca speaking in it.
- **Done (2026-12-10):** round 4's seven questions, answered "all as
  recommended", built and heard (`before-r4q-*`, `after-r4q-*`,
  `after2-r4q-answers-pages`). Question 7 became 4 Tab stops, one for each
  principle, not 1 (see there).
- **Done (2026-12-10):** step 8, the tasks by ear: task 1 right, task 2
  not done, task 3 done but its end not said. One fault fixed and heard
  again (F64); the rest are listed, with five questions ("Questions after
  step 8").
- **Done (2026-12-10):** step 9, the hand-over ("Hand-over", below).
- **Next:** the developer's answers to "Questions after step 8", then a
  person who uses a screen reader (see "Hand-over").
- **Not done:** the tests for the fixes are written and have **not been run**.
- **To play a part again:** `scripts/screen_reader/round.sh NAME 3 documents`.
  The words go to `build/screen_reader/NAME-documents/record.md`. `build/` is
  not in git, so the recordings are only on the computer that made them.
  Round 4's old build: `before-r4-*`, `before2-r4-*`, `before3-r4-*`. The
  fixed build: `after-r4-*`, `after2-r4-signin`. The desktop window:
  `d-after-frame`, `d-after-long-*`.
  Round 3's old build: `before-r3-*`, `before2-r3-*`, `before-r3b-*`,
  `before-r3c-*`. The fixed build: `after-r3-*`, `after2-r3-inside`,
  `after-r3b-*`, `after-r3c-*`. Round 2's answers: `before-answers-*`,
  `after-answers-*`, `again-answers-*`.
- **Do not build while a part is playing.** The app serves the built files.
- **Do not switch on your own Orca while a part is playing.** Your Orca ends
  the hidden one. The script then stops and says so.

## Hand-over

Step 9, 2026-12-10. For whoever takes this on, and for the first session with
a person who uses a screen reader.

**What was done.** Every route in `App.tsx`, in every state the made-up data
could be put in (the list: [screen-reader-pass-states.md](screen-reader-pass-states.md)),
was played with real key presses to Orca 51.2 with Chromium, and the frame and
the report screens again in the desktop window (Electron). An AI agent
compared Orca's words with the screenshots. 64 faults were found (F1 to
F64); each was fixed and heard again, except F32, a layout fault that was
seen, not heard. Four rounds of questions were answered and built. Then a
helper agent did three tasks by ear (step 8).

**Coverage.** Counted in different ways (rounds 1 to 3 per page and state,
round 4 and the window once per part), so not added together:

| Round | Found | Heard | Left out, and why |
| --- | --- | --- | --- |
| 1. The frame, reaching a report | 208 | 200 | 8: the middle choices of "Browser the site sees", the same component as the 3 heard |
| 2. Working through issues | 233 | 233 | 0 |
| 3. The evidence | 770 | 770 | 0 |
| 4. Everything else | 639 | 639 | 0 |
| The desktop window | 767 | 767 | 0 |
| Round 4's questions, step 8 | the controls they changed | heard | 0 |

**Not covered.** Each round's "States … that were not made" says which
states and why. In short:

- Anything that reaches outside this computer: a real sign-in (the helper
  app, a sign-in proxy, a site's password page), a real AI download or AI
  suggestion, links to scanned sites, "Give feedback". Their controls were
  heard; they were not used, or used with stand-in answers.
- Sign-in reports' Pages visited, images and documents; a saved copy that
  is missing; more than one page state on a page; more than 200 images in
  one table; Google sign-in's ended and failed notices.
- Other screen readers (NVDA, JAWS, Narrator, VoiceOver, TalkBack),
  braille, and how the speech sounds. Firefox. Touch screens, screen
  magnifiers and voice control.
- A person. The listener was an AI agent, and so was the helper in step 8.
- The tests written for the fixes have not been run.

**Open.** "Still open", "Questions after step 8", the step 8 items left as
they are, and "Differences that are not ours" (Orca's and Chromium's own).

**For a screen reader user.** Give them the tasks, not the keys: find the
most important issue in a report and the pages that have it; mark one
occurrence as fixed; start a scan and know when it has finished; compare
two reports. Tell them the known differences and the open faults above,
and that only Orca was tried, by an agent. Before that, someone should
spend half an hour with NVDA on Windows on round 2's task (working through
issues), where screen readers differ most.

## The setup, proved

Orca 51.2, Speech Dispatcher 0.12.1, Xvfb, openbox and xdotool run in the
container, on a display and message bus of their own. The app runs on made-up
data, never `data/audit.db`. Orca's words come from its debug log, after real
key presses. The Reports part was played twice on one build: 732 of the 736
lines of the record were the same. The other 4 differ in timing only, such as
"Loading page…" one phrase earlier.

## Round 1: what was wrong, and what is said now

Words are Orca's own; "…" marks words left out here. "Effect" is how much the
fault gets in the way. All causes are in our code. The number F14 is not used. F19 and F20 were found
while the answers below were built.

| No. | Screen and step | Shown | Said before | Kind, effect | Cause | Said after | Standard |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F4 | Search: Down, then type "localhost" | The list is filtered as you type | "Browse mode, No more large objects. No more combo boxes. …". Only "lo" reached the box. Closing left focus on nothing | Wrong, lost focus. **Blocks** | Search was a `div` with no combobox or native dialog, so Orca took the letters as its own commands | "Search, editable combo box, … opens listbox", "4 results. First: localhost:9"; Escape goes back to what opened it | 4.1.2, 2.4.3 |
| F15 | Reports: delete a report | The row goes, the site's count changes | "Reports · Axcess, document web". Focus on nothing | Not said, lost focus. **Blocks** | The pressed button went with its row; no message | "… Hide scans for http://localhost:8794, 2 scans, expanded button, … Report #4 deleted." (see "Still open" on the 2) | 2.4.3, 4.1.3 |
| F17 | A refused action: Delete, Scan again, start after sign-in | A red message | Delete: "Reports · Axcess, document web", without the error | Not said, lost focus. **Blocks** | The button was `disabled` while it waited, and a browser takes focus from a disabled button | "… Delete report 3, button, Browse mode, Report #3 was not deleted. Try again. Details: The report is in use."; focus stays on the button | 2.4.3 |
| F12 | A running scan, after "Pause live updates" | "Paused" | "42% checked: 3 of 7 pages found so far.", and the page left for the report | Wrong. **Blocks** reading | The report gate fetched the scan again every 15 seconds | Nothing, for a whole reading of the page and its table | 2.2.2 |
| F19 | New scan, two problems listed: put one right | Type the address | At the first letter: "notification, The scan could not start Fix these problems…, Browse mode, No more tables. …". Only "https://h" reached the box | Wrong, lost focus. **Blocks** | The error box took focus each time its list changed, not only after "Start" | "Will scan app.example.test/ and every page under it, after you sign in."; the whole address is typed and focus stays | 3.2.2 |
| F20 | A report that is not there, left alone | A card that does not change | Every 15 seconds: "Loading report…, Report not found This report is not in Axcess. …". Focus on its button was lost | Too much, lost focus. Slows | Each identity check took the card away and put it back | Nothing in 35 seconds; focus stays on "Go to Reports" | 2.4.3, 4.1.3 |
| F10 | New scan: Right on the "Public website" tab | The other tab is chosen | "Site with a sign-in…, page tab, form, … entry": focus had left the tabs. Left then said nothing | Lost focus. Slows | The new form's address box took focus as it appeared | "Site with a sign-in or two-step sign-in (2FA), page tab"; Left: "Public website, page tab" | 3.2.1 |
| F18 | New scan, search settings: "Add search field" and "Remove search field 2" | Fields appear above the button, or go | Add: nothing, and the next Tab went past the new fields. Remove: "leaving panel. … leaving main content.", focus on nothing. The help under "Search result locator" was not said with its box | Not said, lost focus. Slows | No focus move; help not tied to its box | Add: "Search field 2, panel, Field 2: find it by, combo box, …". Remove: "Add search field, button, Search field 2 removed." The help is said | 2.4.3, 4.1.3, 1.3.1 |
| F3 | Moving to a page | The page and its heading | Coverage: "main content, Showing all 50 criteria". Scan page: "clickable" | Not said. Slows | The focus move cut off the "page loaded" message | "main content … What Axcess checks page loaded"; "Scan status page loaded" | 4.1.3 |
| F1 | Reports, left alone | A line that comes and goes | "Checking access to sign-in scans…" every 15 seconds | Too much. Slows | The message was shown for every repeated check | Said once | 4.1.3, usability |
| F13 | A running scan with details open | A line that changes every 2 seconds | "Checking for new scan activity… On. This page checks every 2 seconds." again and again | Too much. Slows | That line was a live region | Only your own change: "Live updates are paused. The scan continues in the background." | usability |
| F7 | New scan: switches and checkboxes | A label, with help under it | "Check for keyboard traps A keyboard trap is a control… on switch". One box had a name of about 60 words | Too much. Slows | The help was inside the label, so it was part of the name | "Check for keyboard traps, on switch, A keyboard trap is a control…" | 4.1.2 |
| F11 | New scan: type localhost:8794 | "Will scan localhost/…" | "invalid entry … Entry valid." | Wrong. Slows | `type="url"`: the browser wants https://, Axcess does not | "Will scan localhost/ and every page under it." | 3.3.1 |
| F16 | Continue scan, when the site needs a user name | Two sentences that say why | "Continue report #7 (http://127.0.0.1:8795)?, dialog, User name, entry" | Not said. Slows | Focus opens after the sentences | The sentences are read before "User name, entry" | 1.3.1 |
| F5 | Closing Search or the shortcuts list | The page as it was | "Reports page loaded, Sorted by Scanned, newest first." | Too much. Minor | Old messages stayed on the page | Only the control that gets focus | 4.1.3 |
| F2 | Reports: a site's row | http://127.0.0.1:8795 | "Show all 1 scan for http:/ / 127. 0. 0. 1:8795 1 scan" | Wrong. Minor | Line-break marks inside a button's name | "Show scans for http://127.0.0.1:8795, 1 scan" | 4.1.2 |
| F8 | The side menu, on New scan and in a report | "Reports" marked as the section | "Reports, (Current page)", of a link to another page | Wrong. Minor | `aria-current="page"` on the section | "(Current item)" | 1.3.1 |
| F9 | The shortcuts list, and Search's name | ⌘/Ctrl + K | "⌘/Ctrl + K", which a speech engine says as "slash Control plus K"; Search's name had only the Mac key | Wrong. Minor | A symbol with no words | "Command or Ctrl + K" | usability |

F6, the side menu button, is question 7 below.

## Round 2: what was wrong, and what is said now

The same table for Issues, one issue type and its pages, the older lists of
images and rule checks, one image, and Product roadmap. All causes are in our
code. Rows F21 to F25 are one fault in five places: what was pressed goes away,
or becomes unavailable, and focus goes with it.

| No. | Screen and step | Shown | Said before | Kind, effect | Cause | Said after | Standard |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F21 | Images by group and rule checks by rule: "Change status of all 12", refused | A red message beside the button | "Images, grouped by issue type · Axcess, document web, Browse mode". In one of two recordings the error was not said at all. Focus on nothing | Not said, lost focus. **Blocks** | The button was `disabled` while it waited. Both screens had their own copy of it | "main content, Changing…, button grayed, … Change status of all 12, Made-up failure."; focus stays | 2.4.3, 4.1.3 |
| F22 | One image: "Save status", then cancel the reason | "Status not changed" | "Image details · Axcess, document web, Browse mode", without the message. After a status was saved, focus was on nothing too | Not said, lost focus. **Blocks** | The button was `disabled` as soon as there was nothing new to save, which is what a save leads to | "main content, Save status, button grayed, Browse mode, Status not changed"; focus stays | 2.4.3, 4.1.3 |
| F23 | Rule checks for one criterion: choose a status in a row | The new status, "Status saved" | "Status for occurrence 1, combo box, New, opens listbox, Status saved", after Reviewing was chosen. Focus on nothing | Wrong, lost focus. Slows | The menu was `disabled` while it saved, and showed the old status until the list came back | "Status for occurrence 1, combo box, Reviewing, opens listbox, Status saved"; focus stays | 2.4.3, 4.1.2 |
| F24 | Any table: "Clear filters" | All rows; the filter line goes | "14 images." Focus on nothing, so the next Tab started elsewhere | Lost focus. Slows | The button goes with its line | "Filter images 1 active, collapsed button, … Filter images, collapsed, 14 images." Focus is on the Filter button (see "Still open" on "1 active") | 2.4.3 |
| F25 | Rule checks: open "WCAG 1.1.1", and go back | The criterion's list; then all criteria | "Loading…, Showing 1–10 of 48 occurrences · Page 1 of 5", and not which criterion. Going back: nothing. Focus on nothing both times | Not said, lost focus. Slows | Only the end of the address changes, so the app did not treat it as a new page | Opening: "WCAG 1.1.1· 48 occurrences on 24 pages · Level A, heading 2"; focus is on that heading. Going back: "header, WCAG 1.1.1, link heading 3"; focus is on the link that was used | 2.4.3 |
| F26 | Opening Issues, an issue type, or Product roadmap | The page | Issue type: "Images have no alt text for screen readers, Showing 1–10 of 24 pages · Page 1 of 3, Sorted by Issue occurrences, highest first., Showing 1–10 of 24 pages · Page 1 of 3, Issue evidence page loaded" | Too much. Slows | The shown lines for order and range were live regions | "Images have no alt text for screen readers, Issue evidence page loaded". A sort, filter or page turn is still said | 4.1.3, usability |
| F27 | A page that could not load | One criterion: an empty list. All criteria, rules, grouped images: "Loading…" for ever. An issue type: "Issue type not found… may have been fixed". Roadmap: "Showing 0 of 0 rows". One image: one red sentence | The same untrue words, or nothing. Issues: "No more headings." | Wrong, not said. **Blocks** | A failure was shown as "not found", as an empty list, or not at all | "This report could not load. Nothing in the saved report has changed. Reload the page to try again. Details: Made-up failure." once, then "This report could not load, heading 1" and "Go to Reports" | 4.1.3, 1.3.1, 2.4.6 |
| F28 | Tables: what a row is about | Page names, image numbers | An issue type's pages: "1 row header, Checked by a person column header, Not checked yet". Images and rule checks: no row name at all | Wrong, not said. Slows | The row's number was its header, or nothing was | "Product 1 row header, Checked by a person column header, Not checked yet"; "Image #2 row header, …"; "Product 1 , opens in the page inspector, occurrence 1 row header, Status column header, …" | 1.3.1 |
| F29 | Issues: moving along a row | "Mostly sure" under "How sure" | "How sure What does “How sure” mean? column header, Mostly sure" | Too much. Slows | The "?" beside the title was part of the column's name | "How sure column header, Mostly sure" | 1.3.1 |
| F30 | Grouped images and rules: H, next heading | One card for each group | Only the page's title | Not said. Slows | The cards had no headings | "CRITICAL Essential image, missing alt 12 images · 12 occurrences, expanded button heading 2" | 1.3.1, 2.4.6 |
| F31 | Names of links and boxes | "Open live page ↗", "Page details", "Open the evidence for this occurrence" in every row; a search box; two status chips | "Open live page ↗ of Product 1"; "Page details", alike in every row; the box was only "Search"; "1 New1 Reviewing"; "Product 1 , opens the saved copy with this issue type marked" as the link's name | Wrong. Minor | Signs inside names, names without their page, no words between chips | "Open live page of Product 1"; "Page details for https://shop.example/products/2"; "Search images"; "1 New,1 Reviewing"; "Product 1, link, Opens the saved copy with this issue type marked." | 2.4.4, 4.1.2 |
| F32 | One image in a 335 px window | The whole page scrolls sideways | (Seen, not heard) | Layout. Minor | The status menu and its label needed 361 px side by side | The label is above the menu where the two do not fit, also in the group bar | 1.4.10 |

The 35 seconds alone (F1, F12, F20): ten screens, with focus on a control.
Nothing was said and focus stayed, on the old and the fixed build. Not left
alone: the list of all WCAG criteria, which is the same page as one criterion.

**What is shared now.** One bar for "one status for a whole group"
(`BulkStatusBar`), one message for a table's range (in `PagedTable`), one way
back from "Clear filters" (in `ActiveFilters`), and one card for a page that
cannot load (`PageUnavailable`). So Reports, Images, Documents, Pages visited
and Compare changed too. Reports was played again on the final build (a site
open, page numbers, empty, could not load, delete, "Report not found"): round
1's words are still said, and a page turn is said once. The others are for
rounds 3 and 4.

**A fault of round 1's own.** "Report not found" was an alert around the whole
card. "Read everything" stopped in front of it on four pages of four, and Orca
read the whole card again each time the reader moved into it. The card is now
plain, and a short message says it once.

## Round 3: what was wrong, and what is said now

Pages visited, Page details, the Page inspector, Images, one image,
Documents, one document, and a fix suggestion (AI) with made-up answers from
the AI service. All causes are in our code. Old build: `before-r3-*` and,
with corrected steps, `before2-r3-*`, `before-r3b-*`, `before-r3c-*`. Fixed
build: `after-r3-*`, `after2-r3-inside`, `after-r3b-*`, `after-r3c-*`.

| No. | Screen and step | Shown | Said before | Kind, effect | Cause | Said after | Standard |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F33 | Documents: opening the page | The table; its order line | "Loading documents…, Recommended order: Mostly sure first, then Not sure, then Could not check." on every opening, in the middle of the side menu | Too much. Slows | The order line was a message of its own that spoke when it appeared (round 2's F5, left for round 3) | Nothing about the order on opening. "Back to recommended order" says "Recommended order: Mostly sure first, …" | 4.1.3 |
| F34 | Documents: search and filter | The rows; "18 of 39 shown" | Search "zzzz": nothing. Search "permit": "Text unselected." A filter: "checked, Showing 1–10 of 18 documents · Page 1 of 2" | Not said. Slows | Documents had no count message; Issues has one | "0 of 39 documents shown, filtered.", "1 of 39 documents shown, filtered.", "checked, 18 of 39 documents shown, filtered.", and after Clear filters "39 of 39 documents shown." | 4.1.3 |
| F35 | One document: opening it | The document | "Loading page…, Sorted by Page URL, A to Z." | Too much. Slows | The pages table's line held the hidden-links check's progress, and its end changed the line | Nothing about the order on opening | 4.1.3 |
| F36 | One image or document: the pages it appears on | A row number, then the page | "1 row header Page title column header, row 2, column 2, Home, opens the saved copy … marked, link" | Wrong. Slows | The row's number was its header (F28 on the other tables) | "row header, row 2, column 2, Home, opens the saved copy … marked, link"; along a row: "Product 1, opens the saved copy with offer-1.png marked row header Row number column header 1" | 1.3.1 |
| F37 | A list or item that cannot load: Documents, one document, Images, one image, Pages visited, Page details | One red sentence in a card. Images: the same, and Orca said nothing of it | Images: "Loading page…" only. Page details: "invalid, grayed, This page’s details could not load. Reload the page to try again. Details: Made-up failure." Pages visited: "The list of pages visited could not load. Nothing in the saved report has changed. Reload the page to try again." Page 999: "This page is not part of this report. Check the link, or go back to the Issues table." No heading on any | Not said, wrong. **Blocks** (Images) | Each screen had its own red card, with `role="alert"` and no heading | "This scanned page could not load. Nothing in the saved report has changed. Reload the page to try again. Details: Made-up failure.", once; then "heading 1" and a "Go to Pages visited" link. The same card on the others ("The images could not load", "This image could not load", "The list of documents could not load", "This document could not load", "The list of pages visited could not load"; "Image not found", "Document not found", "Scanned page not found") | 4.1.3, 1.3.1, 2.4.6 |
| F38 | Images: opening the page | The count line | "14 images. The ones that need alt text come first." on every opening | Too much. Slows | The count line was a live region | Nothing on opening. A group button: "pressed, 12 images. The ones that need alt text come first." | 4.1.3 |
| F39 | Images: "Don’t show again" on the message that the local AI check is off | The message goes | "clickable". Focus went to the table's card, which Orca names by all its text | Not said. Slows | The button goes with its message, and nothing said so | "The message is hidden. Each row still says that the local AI check is off." Focus goes to the same card | 4.1.3 |
| F40 | One image: the window title | "Image #2" | "Page not found · Axcess" for every image | Wrong. Slows | The address of one image had no title | "Image · Axcess" (see "Round 3's questions", 2) | 2.4.2 |
| F41 | Page details with fix suggestions (AI) | "AI suggestion" under each occurrence | On opening: "Ready." two or three times, or "Waiting to start. 1 ahead of it." twice, in the middle of the side menu | Too much. Slows | Each suggestion's status was a live region that held the sentence | Nothing on opening; the status is read where it is shown, and said when it changes | 4.1.3 |
| F42 | Page details: "Helpful" on a suggestion, refused | "Axcess could not save your answer. Try again." | "Axcess could not save your answer. Try again." and focus on nothing | Lost focus. Slows | The button was `disabled` while it saved (F17) | "Axcess could not save your answer. Try again."; focus stays on "Helpful" (`after-r3b`) | 2.4.3 |
| F43 | Page inspector: "Previous element" back to the first element (and "Next element" to the last) | The button turns grey | "Flagged element 1 of 6: Heading level 1, “Image gallery”", then focus on nothing; the next Return did nothing | Lost focus. Slows | The button became `disabled` under the reader's focus | The same words; focus stays on the grey button, which says it is unavailable (`after-r3c`), as the tables' page buttons do | 2.4.3 |

The 35 seconds alone: Documents, one document, Images, one image, Pages
visited, Page details and the Page inspector, on the old and the fixed
build, with focus on a control. Nothing was said and focus stayed.

## Round 4: what was wrong, and what is said now

Compare reports and What changed, Coverage, Settings, Export, deleting a
report, the sign-in report pages (with stand-in answers for the sign-in API),
the Page inspector's page states, AI features, the first-launch AI welcome,
other screens, and 320 px. All causes are in our code. Old build:
`before-r4-*` and, with corrected steps, `before2-r4-*` and
`before3-r4-settings`, `before3-r4-pairing`. Fixed build: `after-r4-*` and
`after2-r4-signin`.

| No. | Screen and step | Shown | Said before | Kind, effect | Cause | Said after | Standard |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F44 | Sign-in scan: 35 seconds with focus on a control, and while a scan runs | The counts; "Refreshing counts…" for a moment | "Refreshing counts…" 11 times in 35 seconds (28 times in the part), over whatever was being read; while a scan ran, the whole progress card again at each refresh | Too much. Slows | "Refreshing counts…" was a live region, and so was the whole card while a scan ran | Not said on its own. After the first fix the card still read itself 3 times; it is no longer a live region (`after2-r4-signin`) | 4.1.3 |
| F45 | Sign-in scan: "Create pairing code" | The one-time code, for a moment | "Pairing code created. It appears below, only in this browser tab." Then the code and the certificate ID were gone from the screen within 15 seconds, and nothing said so | Lost content. **Blocks** pairing for anyone who needs more than a few seconds | The page cleared both whenever the 15-second identity check ran, though the check keeps the person's fingerprint so that a repeat "does not itself look like an identity change" | The code is still there after the check repeats (seen at 16 seconds, `after-r4-pairing`), and "I entered it, hide pairing code" is reached. It is still cleared when the check fails or the person changes | 2.2.1 |
| F46 | Sign-in scan: "Prepare sign-in", "Stop sign-in scan", "Create pairing code", "Download redacted summary" | The button greys while it waits | "Prepare sign-in, Ready for you to sign in. …", then focus on nothing | Lost focus. Slows | The buttons were `disabled` while they waited (F17) | "Ready for you to sign in. …" with focus still on "Prepare sign-in"; "Sign-in scan stopped. …" with focus on "Stop sign-in scan" | 2.4.3 |
| F47 | Sign-in scan: an action that fails | The server's words | "notification, Made-up failure." | Not said what failed. Slows | Only the server's message was shown | "Axcess could not prepare the sign-in. Made-up failure."; the same for creating the code, downloading the summary and stopping | 3.3.1 |
| F48 | Sign-in pages that cannot open: a bad number, the identity check failed, the report could not load | One sentence | "This sign-in scan number is not valid." and "Made-up failure.", with no heading | Not said where. Slows | The sign-in pages had their own one-line errors (F37 on the others) | "Report not found, heading 1, This sign-in scan number is not valid. Check the address, or open the report from Reports.", then "Go to Reports". "Axcess could not confirm your access, heading 1" and "This report could not load, heading 1" | 1.3.1, 2.4.6 |
| F49 | Manual checks (sign-in): opening the page | "No result saved yet." or "Last saved …" under each box | "No result saved yet. Last saved 12/9/2026, 9:20:00 AM." on opening, and again after each identity check | Too much. Slows | The line under each box was a live region | Nothing on opening; the line is the box's description. A save says its result once: "Could not save this result: Made-up failure." | 4.1.3 |
| F50 | Dates on the sign-in scan, manual checks and the Page inspector | "12/9/2026, 3:37:23 PM" | "Saved 12/9/2026, 3:37:23 PM" | Not the same form as elsewhere | Each screen wrote its own date | "Saved Dec 9, 2026, 3:37 PM", the shared form (`exactTime`) | 3.2.4 |
| F51 | Coverage, What Axcess found: "Reports to count" | The counts change | "invalid grayed, opens listbox, Not in a document.", then focus on nothing | Lost focus. Slows | The menu was taken away while the new counts loaded | Focus stays on the menu, and its new choice is said | 2.4.3 |
| F52 | Coverage, What Axcess checks: each criterion square | 49 squares | "1.1.1 A. Non-text Content. Axcess partly checks. Not in your filter." on every square, with no filter on (504 times in the part) | Wrong. Slows | The condition was the wrong way round | No "Not in your filter." without a filter | 1.3.1 |
| F53 | Compare reports: the list of reports fails | "The list of reports could not load. Try again later." | "Loading the list of reports…" only | Not said. Slows | The failure line was not a status | "The list of reports could not load. Try again later." | 4.1.3 |
| F54 | What changed: settings that differ | Their names | "4 settings: alfa capture, Rule check (Alfa), alfa focus screenshots, Maximum pages." | Not plain. Slows | 19 settings had no plain name, so their code names were shown | "Rule check (Alfa) in page states, Rule check (Alfa), Rule check (Alfa) screenshots with focus on the element, Maximum pages" | 3.1.3 |
| F55 | Export: "Copy fix brief" | "Copied" for a moment | "Copying the fix brief…", then the long description again; "Copied" never said | Not said. Slows | The button's state was put in its description | "Copying the fix brief… Copied the fix brief. Paste it into your coding agent." | 4.1.3 |
| F56 | Export at 320 px | The panel runs off the right edge | (Seen) | Cut off | The panel hung from the button's left edge | (Seen) The panel fits the screen | 1.4.10 |
| F57 | The report's views at 320 px | The tabs on two lines | (Seen) The current tab's fill covers "Issues" and "Documents" | Hard to read | The fill used only a left and a width | (Seen) The fill covers only the current tab | 1.4.3 |
| F58 | AI features: "Download and set up", "Pause download", "Resume download" | The button changes | "leaving main content.", then focus on nothing | Lost focus. Slows | The button was replaced by another | Focus moves to the new button: "Pause download, button", "Resume download, button, … Download paused. What is already downloaded is kept." | 2.4.3 |
| F59 | AI features: "Keep them" on "Remove AI features?" | The question closes | Nothing, and focus on nothing | Lost focus. Slows | The question's buttons left the page | "Remove AI features, button", with focus on it | 2.4.3 |
| F60 | AI features: each size | Title, then a line under it | "Small (suggested for this computer) Fastest, but fewer usable answers … 1.6 GB download., selected radio button, Fastest, but fewer usable answers …" | Too much. Slows | The radio was named by all its text, and described by the line too | "Small (suggested for this computer), selected radio button, Fastest, but fewer usable answers …" | 4.1.2 |
| F61 | First-launch AI welcome: a choice that is not saved | The server's words | "Made-up failure." | Not said what failed | Only the server's message was shown | "Your choice could not be saved. Made-up failure." | 3.3.1 |
| F62 | Page inspector: a saved page state | "A copy the scan saved", and under it "Axcess loaded this page just now" | "… Axcess loaded this page just now. This issue type has no element to mark." | Wrong. Slows | The line knew only one kind of saved copy | "This is the copy the scan saved. This issue type has no element to mark." (`after3-r4-states`) | Plain-language rule 5 |

The 35 seconds alone, with focus on a control: Compare reports, What
changed, Coverage, Settings, the Page inspector with page states and AI
features said nothing, and focus stayed, on the old and the fixed build.
The sign-in scan page then still lost focus every 15 seconds; it no longer
does (see "Round 4's questions, and what was built", 1).

## Coverage of round 1

Each control counted once, where it is the same component with the same job
(50 rows of one table have one "Delete").

| | Controls |
| --- | --- |
| Found | 208 |
| Heard | 200 |
| Left out | 8 |

The 8 are the middle choices of one menu, "Browser the site sees". Its first,
second and last choices were heard, and the others are the same component.

Per page and state, on the fixed build. "Found" here counts repeats. "The page
area" is the unnamed `main` region: a place focus is put, not a control.

| Page | State | Found | Heard | Left out |
| --- | --- | --- | --- | --- |
| Frame | Side menu, folded menu, narrow menu, skip link, Search, shortcuts list | by key steps | all | – |
| Reports | A site open | 41 | 40 | the page area |
| Reports | Counts not known | 41 | 40 | the page area |
| Reports | Empty | 11 | 10 | the page area |
| Reports | Sign-in scans: none; one | 42; 44 | 41; 43 | the page area |
| Reports | Page numbers, search with no match, sort, loading, error, delete, continue, compare | by key steps | all | – |
| New scan | All four sections open | 56 | 55 | the page area |
| New scan | Search settings, two fields | 51 | 50 | the page area |
| New scan | Browser menu open | 62 | 53 | the page area, 8 menu choices |
| New scan | No Alfa, no OCR, no AI model | 43 | 42 | the page area |
| New scan | AI ready, wrong input, refused by the server, settings copied, 335 px | by key steps | all | – |
| Sign-in | Window open; closed | 16; 17 | 15; 16 | the page area |
| Sign-in | Cancelled | 23 | 22 | the page area |
| Sign-in | Two steps with Google: step 1; step 2 | 16; 16 | 15; 15 | the page area |
| Sign-in | Not available on this server | 22 | 21 | the page area |
| Google sign-in | Window open; closed | 16; 17 | 15; 16 | the page area |
| A scan's page | Running, details open | 15 | 14 | the page area |
| A scan's page | Preparing the report; sign-in scan | 14; 14 | 13; 13 | the page area |
| A scan's page | No report; blocked by the site | 13; 14 | 12; 13 | the page area |
| A scan's page | Not found | 12 | 11 | the page area |
| A report as it opens | Stopped; address did not answer | 36; 22 | 35; 21 | the page area |

For "Not found" and for one sign-in scan in Reports, the script's own table
says "not reached" for a few controls. The record shows Tab reaching each of
them: the page had swapped the elements during the reading (F20, and "Still
open").

The sign-in scan's running page was read whole, then the scan ended, so its
Tab keys landed on the report. Its controls are those of any running scan.

### States of round 1 that were not made

| State | Why |
| --- | --- |
| Google sign-in: expired, failed, ended | The same notice component as the site sign-in's, which was heard |
| "Opening the window…", "Starting the scan…" and other short waits | Not held open long enough to listen to |
| The sign-in that is already waiting ("Axcess keeps one sign-in at a time…") | Not made; one sentence on a card that was heard |
| Sign-in scans: page numbers, and the statuses other than Complete | The same table parts as the public reports |
| Only sign-in scans, no public report | Not made |
| The other wrong-input sentences (too long, not a whole number) | The same box and field message, heard with other sentences |
| The AI welcome, and a report inside Compare | Round 4 |
| "Give feedback", "See how to set up sign-in scans", links to scanned sites | Listened to, not used: they leave this computer |

## Coverage of round 2

Counted as in round 1: each control once, numbers made alike.

| | Controls |
| --- | --- |
| Found | 233 |
| Heard | 233 |
| Left out | 0 |

The six choices of a status menu were heard too, and are not in the number.
The choices inside "Export report" are not in it either: round 4.

Per page and state, on the fixed build. "Found" counts repeats. What was not
heard is never a control: it is the unnamed page area, a table's region or a
page-number area, which focus can be put in or which holds controls.

| Page | State | Found | Heard | Left out |
| --- | --- | --- | --- | --- |
| Issues | 14 issue types, two pages | 53 | 51 | the page area, the table's region |
| Issues | Could not load; no issues | 12; 22 | 11; 21 | the page area |
| Issues | "In an image"; sorted, filtered and searched from the address | 38; 41 | 36; 39 | the page area, the table's region |
| Issues | 335 px | 47 | 45 | the page area, the table's region |
| Issues | Sections and menus open | 68 | 67 | the page area |
| Issues | Waiting, sort, search, filter, page numbers, delete (cancelled, refused, done) | by key steps | all | – |
| An issue type | 24 pages; a type in another report | 49; 33 | 48; 32 | the page area |
| An issue type | Not found; could not load | 13; 13 | 12; 12 | the page area |
| An issue type | Guidance, search, sort, page numbers | by key steps | all | – |
| An issue type's pages | 24 pages; not found | 50; 14 | 49; 13 | the page area |
| Screenshots | Two; none; before and after; not found | 16; 16; 16; 14 | 15; 15; 15; 13 | the page area |
| Images, one table | 14 images | 44 | 43 | the page area |
| Images, one table | Filter, search, no match, could not load | by key steps | all | – |
| Images by group | Two groups, both open | 55 | 51 | the page area, 2 regions, 1 page-number area |
| Images by group | Group status (saved, cancelled, no reason, refused), pages of an image, could not load | by key steps | all | – |
| One image | A file; a graphic in the page code | 20; 20 | 18; 19 | the page area, the table's region |
| One image | Could not load; not found | 11; 11 | 10; 10 | the page area |
| One image | Status saved, cancelled, refused, by number key; 335 px | by key steps | all | – |
| Rule checks by criterion | All; none ran | 34; 15 | 33; 14 | the page area |
| Rule checks by criterion | One criterion; one that is not there | 83; 17 | 81; 16 | the page area, 1 page-number area |
| Rule checks by criterion | Opening and going back, filter, a row's status, could not load | by key steps | all | – |
| Rule checks by rule | 12 rules, two open; none ran | 141; 15 | 136; 14 | the page area, 2 regions, 2 page-number areas |
| Rule checks by rule | Group status (saved, refused), filter, could not load | by key steps | all | – |
| Product roadmap | Both tables; could not load | 36; 11 | 33; 10 | the page area, 1 region, 1 page-number area |
| Product roadmap | Sort, filter, page numbers | by key steps | all | – |

### States of round 2 that were not made

| State | Why |
| --- | --- |
| The Export menu on Issues | Round 4. Its button was heard |
| Sign-in reports | Round 4, with the other sign-in pages |
| "Stop the scan before you delete this report" | Not made. One sentence beside a button that was heard |
| "Dismiss message" beside a saved status | It needs the setting "keep messages until I dismiss them" (Settings, round 4) |
| "No images have this status", "No issues have this status", "Show all statuses" | Every status has an occurrence in the made-up report. The same empty card was heard with other words |
| "N pages could not be loaded", "The same element is also on N other pages" | Not in the made-up report. Plain sentences |
| More than 200 images in one table | The made-up report has 14. See "Still open" |
| Links to scanned sites, "About this rule", "Give feedback" | Listened to, not used: they leave this computer |

## Coverage of round 3

Counted as in rounds 1 and 2, on the fixed build (`after-r3-*`,
`after2-r3-inside`, `after-r3c-previous`). "Found" counts a control again on
each page and state where it is shown. Not counted as controls: the unnamed
page area (30), and the parts that a link or a button can put focus in but
that do nothing themselves: an occurrence's card on Page details or a table's
card (21), a suggestion's "AI suggestion" heading and first line (20), a
table's region or page-number area (5).

| | Controls |
| --- | --- |
| Found | 770 |
| Heard | 770 (769 in the parts above, and "Previous element" in its own part) |
| Left out | 0 |

Every choice of each menu was heard: the image filter's verdicts, the
document filter's 15 choices and its dates, a suggestion's two audiences.
What is inside each part that opens was read line by line
(`after2-r3-inside`): "What was checked", the labels' meanings, the
inspector's four sections and "How Axcess loaded this page". Not opened:
a suggestion's "About this suggestion" (its button was heard). One sort per
table was pressed (the other sort buttons were heard, not pressed).

| Page | State | Found | Heard | Left out |
| --- | --- | --- | --- | --- |
| Pages visited | 24 pages; a 404 page; a page that did not load; no pages | 57; 35; 20; 12 | all | – |
| Pages visited | Sort, page 2, download (saved, refused), could not load, waiting, report not found | by key steps | all | – |
| Page details | Grouped occurrences and a screenshot; 9 occurrences and 7 images | 15; 20 | all | – |
| Page details | A 404 page; a page that did not load; not found | 13; 13; 13 | all | – |
| Page details | Could not load, waiting | by key steps | all | – |
| Page details, fix suggestion (AI) | Ready, under 9 occurrences; models missing | 110; 20 | all | – |
| Page details, fix suggestion (AI) | Offered, waiting, failed, audiences, copy, feedback refused, database not updated, could not load | by key steps | all | – |
| Page inspector | One issue; another issue | 24; 24 | 23; 24 | "Previous element" on the first element, where it is unavailable. Heard in `after-r3c-previous` |
| Page inspector | Next element, highlights, HTML view, sections open, could not load | by key steps | all | – |
| Images | 14 images; 2 images | 36; 24 | all | – |
| Images | Group buttons, filter, search, no match, hide the message, ZIP (saved, refused), could not load, report not found | by key steps | all | – |
| One image | Two images; not found | 20 and 19; 14 | all | – |
| Documents | 39 documents; a report that did not look for them | 49; 17 | all | – |
| Documents | Sort, filter, search, no match, page 2, could not load, report not found | by key steps | all | – |
| One document | Five kinds (checked, problems, could not check, not a PDF, another site); not found | 18 to 22; 14 | all | – |
| 320 px | Pages visited; the inspector; Documents | 28; 17; 43 | all | – |

### States of round 3 that were not made

| State | Why |
| --- | --- |
| The inspector's page-state picker | The made-up reports have no page states. Round 4, with a report made for it |
| A saved copy that is missing | It loads the live page from the scanned site (see "How the listening went wrong") |
| More than 200 images, and a real AI suggestion | The made-up report has 14 images; no AI model is run (one model at a time on this computer) |
| "Start AI again" and "Choose an AI download" on a failed suggestion | They start or download AI. Seen in the code, not pressed |
| Sign-in reports' Pages visited, images and documents | Round 4, with the other sign-in pages |
| Opening an image, a document or a live page | They leave Axcess or this computer. Their links were heard |

## Coverage of round 4

Counted on the fixed build (`after-r4-*`), and for Settings on the old build
(`before3-r4-settings`): round 4 changed no Settings code, and on the fixed
build Orca lost its place as Settings opened (see "How the listening went
wrong"). Counted differently from rounds 1 to 3: a control is counted once
in each part, by its name, not again on each page and state. It is heard
when Orca said words as it got focus or as it was read. Not counted: the
unnamed page area, a card or an alert that focus is put on, and the
browser's own question window.

| | Controls |
| --- | --- |
| Found | 639 |
| Heard | 639 |
| Left out | 0 |

| Part | What was played | Found | Heard |
| --- | --- | --- | --- |
| Compare reports, What changed | Both panels, Close, choose a report, the history failing and waiting, the change filters, the trend, the data table | 91 | 91 |
| Coverage | The WCAG version menu, the type tiles, search, the criterion squares and their panel, the parts that open; Reports to count, Group by, Open every group; loading, error, no reports | 93 | 93 |
| Settings | Every preset; every radio group, by focus mode and the arrow keys; Reset to defaults; the command-and-agents setting failing to load | 54 | 54 |
| Export | The panel, Remove private details, each download, Copy fix brief | 25 | 25 |
| Deleting a report | From Issues and from Reports, Cancel, refused ("The report is in use."), "Ask before deleting" off | 76 | 76 |
| Sign-in report pages | Every status (waiting, sign-in needed, running, failed, interrupted, stopped), the pairing code, Prepare sign-in, Stop, the download, the issue index, manual checks, each failure, a bad number | 28 | 28 |
| Pairing code | The code, then the identity check repeating | 6 | 6 |
| Page inspector, page states | The state picker, each state, the views | 28 | 28 |
| AI features | Each size, Your own model, model names, download, pause, resume, Remove AI, Keep them | 71 | 71 |
| First-launch AI welcome | Each choice, a choice not saved | 12 | 12 |
| Other screens | About, a page that does not exist, a report that does not exist | 13 | 13 |
| 320 px | Reports, Issues, the views, Export, Settings | 142 | 142 |

Every choice of each menu was heard, except Coverage's "Reports to count",
where two of its five choices were heard (the rest are the same kind of
choice). The parts that open in each step file were opened and read.

### States of round 4 that were not made

| State | Why |
| --- | --- |
| A real sign-in: the helper app, a trusted sign-in proxy, a site that asks for a password | Not on this computer, and it would reach a website. The sign-in pages were played with stand-in answers |
| A real AI download | It downloads gigabytes. Stand-in answers for the AI service |
| Pages visited, images and documents of a sign-in report | Not played. The stand-in answers cover three sign-in pages only: the sign-in scan, its issues and its manual checks |
| A report with more than one page state on a page | The made-up report has one state after a click |

## Differences that are not ours (nothing changed)

Shown on a plain HTML page too, so they are Orca's or Chromium's:

- Reading everything skips an empty text box and a group's heading (`legend`).
- A choice with two lines is said as its first line only.
- A link and its hidden ending run together: "Back toReports", "Give
  feedback(opens in a new tab)".
- A tab is not said to be "selected". Regions and headings are "clickable".
- The last cell of a table row can have the wrong position.
- Opening a window (`dialog`) reads all of it: "Issue guidance" is about 400
  words. Control stops it.
- In a window that scrolls, one Tab lands on the window itself, with a ring
  round it, and nothing is said. The arrow keys scroll it from there.
- "Read everything" can stop early, at "banner", when content arrives while
  Orca still reads the page it just opened. It happened on both builds, and on
  a plain page on 1 of 2 tries. Starting it again reads on.
- M, next landmark, can stay for ever on the top bar in a narrow window, where
  the trail is on the same line as the menu button. A plain page does the same.
- Words directly in a `p` with `role="alert"` are skipped when reading on.
- A short column name in `abbr` is not used.

Seen only in our app, with the page's accessibility information correct:

- An unavailable radio button (Alfa, Both) is not said to be unavailable when
  reading; a switch is ("grayed"). The reason is read just before them.
- An empty number box is "0". A required box not yet ticked is "invalid entry".
- In Browse mode, arrow keys on radio buttons only move the reading place.
- After opening New scan directly, focus is sometimes on nothing (old and new
  build). Not repeated on demand, and not understood.
- Sometimes Orca loses its place and says nothing for several keys. It
  happened on the old and the new build and did not repeat.

Round 3 (2026-12-09), the same:

- Words in two parts that are shown one above the other run together:
  "Mostly sureit has accessibility problems" (Documents' numbers), "Some
  content sits outside any page region(region)". A plain page
  (`build/screen_reader/plain-dl.html`, part `3-plain`) does the same in every
  form tried, with a space in the source too: "Could not checkfor problems C",
  "Heading E2 pages", "Link FAppears only after G". Our markup was not
  changed for it.
- "Rows reordered" after a sort, and "Could not find current location." after
  the page a reader was on is replaced: Orca's own words.
- After a download, Chromium says "Download complete: (a long code)" and
  "This dialog is not currently focused. Press Alt-Shift A to focus this
  dialog." Our own message follows.
- On Page details with suggestions, Orca read the whole page as it opened,
  and then said nothing on Tab, while focus moved, on the old and the fixed
  build. Played again from the top of the page (`3-suggest-again`), every key
  was said.

Round 4 (2026-12-09), the same:

- After Return on a page-state choice, Orca says the old choice first ("Page
  state, combo box, At page load"), then the new state loads. The menu's
  value is already the new one.
- Opening Settings as the first page of a fresh hidden desktop, Orca twice
  read the whole page, put focus on a radio button near the end, and then
  said nothing for every key ("Insert+a: Not in a document."). Opened later
  in a part, Settings was said in full every time.
- The "Read everything" stop at "banner" was tried on three plain pages
  (`build/screen_reader/plain-banner-a.html`, `-b`, `-c`, part `4-banner`).
  All three read on past "banner", so it is still not explained.

## Round 1's questions, and what was built

The developer answered on 2026-12-08: yes to all, and "say them once" for 6.
Each was played again with the same keys.

| No. | Question | Said before | Said now |
| --- | --- | --- | --- |
| 1 | Stop scan refused: add a message | Nothing, and nothing shown | "Axcess could not stop this scan. Try again. Details: …"; focus stays on "Stop scan" |
| 2 | Delete refused in the Reports table: show it above the table | "The report is in use."; shown cut off as "The rep" | "Report #3 was not deleted. Try again. Details: The report is in use.", shown whole above the table |
| 3 | Error pages with no heading and no next step | "Scan not found" | "Report not found, heading 1", the reason, and "Go to Reports". Also "This report could not load" and "Axcess could not confirm your access" |
| 4 | Progress after every page | One message a page | One for each 10 points or more: "14% checked: 1 of 7 pages found so far. 1 being checked now." The small test site has 7 or 8 pages, so there it is still one a page; a larger scan was not heard, and its test is not run |
| 5 | The address help at each pause in typing | All of the help, then "Will scan…" | Only "Will scan localhost/ and every page under it." The help is still said when the box gets focus. It is also said once more when an error on the box is put right |
| 6 | Two messages said twice | "You cancelled the sign-in. …" twice; the "could not start" box twice | Each once. The box says "The scan could not start Fix these problems, then start the scan:", and the next Tab "List with 2 items, Enter a website address to start from., link" |
| 7 | The side menu button (F6) | Its job and its key twice | "Collapse sidebar (Cmd/Ctrl+B), expanded button" |
| 8 | "Save images from signed-in pages…" far from its switch | After the last section | The next Tab after "Read text inside images (OCR)" |
| 9 | Small repeats | "1 scan" twice in a row; "? clicks deep"; "Pages to scan, region, Pages to scan, panel"; raw dates on hover | "Show scans for http://localhost:9, 1 scan"; "maximum link depth is empty"; "Pages to scan, region"; a date in words |

**Not changed from 9:** "Sorts the table by this column." on each header. It
was added on 2026-12-02 because the developer reported that Orca did not say
those buttons sort, and a comment in `Table.tsx` records it.

**How question 6 was settled.** Eight ways to put focus on a notice were played
on a plain HTML page. A focused paragraph is said twice. A named group is said
once, but not at all when the button last pressed is gone. A plain box that
holds its own words is said once both times, and needs no ARIA. The cancelled
and ended notices use that. The "could not start" box is a named group, which
is safe there: the button that was pressed is still on the page.

## Still open

- After a deletion, focus moves before the list is drawn again, so the site's
  row can be said with its old count ("2 scans") just before "Report #4
  deleted." Moving focus later brought back "invalid grayed", which is worse.
- Settled: the sign-in pages are no longer taken away and put back every
  15 seconds (round 4's questions, 1). Their errors use `ReportUnavailable`
  (F48), their dates `exactTime` (F50), and their buttons `busy` (F46).
  Reports' "Sign-in scans" list still hides itself at each repeat.
- `FixSuggestion`'s "Suggest a fix (AI)", "Try again", "Stop this
  suggestion" and "Suggest again" now use `busy` (F17), but were not heard:
  they need a running AI.
- Settled: Coverage's squares are one Tab stop for each principle, moved
  through with the arrow keys (round 4's questions, 7).
- Coverage: when "Reports to count" changes to a report with no
  occurrences, "Group by" goes while the reader moves to it, and focus falls
  to nothing for one Tab.
- Settled: "Open every group" keeps its name and says "expanded" or
  "collapsed" (round 4's questions, 6).
- Coverage and What Axcess found: a list that cannot load is one sentence
  with no heading.
- A failed download (Export, Pages visited) is said twice: in the button's
  description and in the message.
- Compare reports: pressing "No longer found" says only "pressed".
- Compare reports: Escape does not close "Close report #4 details".
- Pages visited: the sort button is said with its old words and its new
  state, "Page load result problems last. sorted descending", then "Sorted
  by Page load result, problems first." (old and fixed build). Documents and
  Issues say the new words. Not understood; try it on a plain page in round 4.
- One image, and the Documents number hint: a hint that wraps on screen is
  said one line at a time with Down, and its first line twice ("Or press a
  number key: 0 New, … 4"). A plain page where it does not wrap says it once.
  Not tried with a plain page that wraps.
- Page inspector: "Show highlights" says "Flagged element 1 of 6" twice and
  goes back to the first element, wherever the reader was.
- "Clear filters" says the Filter button's old name first: "Filter images 1
  active, … Filter images". Focus moves in the same moment as the count goes.
- The list of all images draws only the rows near the screen when there are
  many (up to 200 a page). A screen reader may then count too few rows. Not
  heard: the made-up report has 14.
- On a column with a "?", moving cell by cell along the header row says only
  the column's name, and not its two buttons. Tab and reading still reach them.
  Every row below is shorter for it (F29).

## Round 2's questions, and what was built

The developer answered "yes to all, as recommended" (2026-12-09); for
question 4, count only this criterion. Each was heard on the build before
and after (`before-answers-answers`, `after-answers-answers`, and
`again-answers-answers-again` for 7 and 10 with more keys).

| No. | Question | Said before | Said after |
| --- | --- | --- | --- |
| 1 | A group's status that was not saved | "Change status of all 12, button, Made-up failure." | "Change status of all 12, button, The status was not changed. Try again. Details: Made-up failure." |
| 2 | An old "Status changed for 10" after a cancelled change | (Seen) The old message stayed beside the button | (Seen) It goes when a new change starts |
| 3 | Filtering images by group, or rules, to one status | "selected" (and nothing, when the number of groups was the same) | "selected, 2 issue types with the status New." and "12 issue types with the status New." |
| 4 | The status filter on one WCAG criterion | "New 51, Reviewing 30, …" (counts of every criterion) | "New 13, Reviewing 8, In progress 8, Fixed 7, Accepted risk 6, Not a problem (false positive) 6" |
| 5 | Delete the report from Issues | "Reports page loaded", then nothing | "Reports page loaded", then "Report #1 deleted." |
| 6 | Window titles of an issue type's pages | "Issue evidence · Axcess", "Pages with this issue type · Axcess", "Issue screenshots · Axcess" | "Images have no alt text for screen readers, Issue evidence · Axcess", and the same for the other two |
| 7 | The number keys on one image | Line by line: "Or press a number key: 0 New, 1 Reviewing, 2 In progress, 3 Fixed, 4" | Line by line: "…Accepted risk, 5 Not a problem (false positive). With a screen reader, use", "the menu." |
| 8 | Focus ring on a group's card | (Seen) Cut off by the card | (Seen) Drawn inside the card |
| 9 | A page with no title | "Untitled, link" | "Untitled, /products/3, link" |
| 10 | While an issue type loads | "axe:image-alt, heading 1" | "Loading this issue type…, heading 1" |

On question 7, Orca says the first line of the hint twice when Down reaches
it in the app (the hint wraps there). On a plain page that does not wrap,
it says the line once. Not changed; see "Still open".

## Round 3's questions, and what was built

The developer answered "all as recommended" (2026-12-09), and kept the new
titles of F37. Each was heard on the build before and after, with the same
keys (`before2-r3q-answers`, `after-r3q-answers`; steps `3-answers.txt`).

| No. | Question | Said before | Said after |
| --- | --- | --- | --- |
| 1 | A page that did not load | "No accessibility problems found on this page", then "No check found a problem on this page. That does not mean the page passes, …" | "This page did not load (Page not found, HTTP 404), so it was not checked", then "No check ran on this page, because it did not load. The load result is under “How Axcess loaded this page”, below." For a page with no answer: "(no answer)" |
| 2 | Window titles of one item | "Page details · Axcess", "Page inspector · Axcess", "Image · Axcess", "Document · Axcess" | "Error response, Page details · Axcess", "localhost:9, Page details · Axcess", "Gallery, Page inspector · Axcess", "offer-2.png, Image · Axcess", "permit-form.pdf, Document · Axcess" |
| 3 | The back link in a 320 px window | (Seen) "‹ _ Report #". Said: "Back to localhost:8794 Report #3" | (Seen) "‹ Report ·": the site goes, but the number is still cut (see below). At 600 px "‹ localhost:8794 Report #3". Said: the same words as before |
| 4 | "Loaded at" | "2026-12-08T16:42:49" | "Dec 8, 2026, 11:42 AM" |
| 5 | "(run make migrate)" | "… needs an update first (run make migrate)." | "AI fix suggestions are turned on, but cannot run yet. Axcess must update its database first. Whoever runs Axcess can do this with the command make migrate." |
| 6 | The copy buttons' names | "Copy Option 1: Smallest change code", "Copy Option 2: Matches nearby code code", "Copy Option 2: Matches nearby code styles" | "Copy the code of option 1", "Copy the code of option 2", "Copy the styles of option 2" |

- **Question 2:** the question's example, "Image #2", was wrong. An image is
  named by its file name everywhere else (its heading, the trail), so the
  title uses that: "offer-2.png, Image · Axcess". The title and the trail now
  take the name from one lookup (`useTitleSubjectName` in `ReportCrumb.tsx`).
  Orca says the title it finds as the page starts to load, which is sometimes
  still the kind alone ("Finished loading Image · Axcess"): the name comes
  with the data a moment later. The window title itself is right.
- **Question 3 did not hold.** At 320 px the top bar gives the back link
  about 90 px, beside the menu button and "New scan", and "Report #3" alone
  needs about 12 px more. The site now shows whole or not at all, so there is
  no stub, but the number is still cut. Making room changes the top bar's
  layout: see "Round 4's questions".
- **Question 1:** the crawler checks only a page that answered with a success
  (2xx); for any other answer it logs "no check ran on it". Pages visited
  still shows 0 occurrences, not "Not checked", for a page that answered with
  an error (only a page with no answer says "Not checked"): see "Round 4's
  questions".

## The desktop window (step 7)

The desktop app's own window (Electron), started by the script on a copy of
the made-up sets (`START=electron:SET`), with nothing downloaded or opened
outside. Round 1's frame and round 2's report screens were played again in
it (steps `d-*.txt`); 720 px, the window's narrowest, stands for the narrow
screens. Recordings: `d-after-frame`, `d-after-long-*`, `d-after2-frame`,
`d-after3-*`, and a plain page in the window, `d-plain-plain`.

On Tab, the window says what the browser says for the same steps
(`after3-r2-*`, compared phrase by phrase): the only differences are links
already visited, screens changed since round 2, and "opens in your web
browser" for outside links.

| No. | Screen and step | Shown | Said before | Kind, effect | Cause | Said after | Standard |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F63 | Every screen, desktop window: "Give feedback" | The link | "Give feedback (opens in a new tab), link", described as "Give feedback (opens in your web browser)" | Wrong. Slows | The name had "opens in a new tab" written in; the title used the shared phrase | "Give feedback (opens in your web browser), link" (`d-after2-frame`). In the browser it is still "opens in a new tab" | 3.2.4 |

| | Controls |
| --- | --- |
| Found | 767 |
| Heard | 767 |
| Left out | 0 |

Counted as in round 4, once in each part by name, not counting the areas
that Tab can stop on without being a control (a table's region, page
controls, the guidance window: 15). "Clear filters" on Images, on the
status filter and on one rule was not reached: the steps, copied from round 2, typed "r"
into a filter that is no longer a menu, so no filter was on. It was heard in
the browser in round 3.

## Round 4's questions

Asked once, at the end of round 4. The first option is the one recommended.

1. **The sign-in pages lose focus every 15 seconds.** While Axcess checks
   who is signed in, the sign-in scan, its issues and its manual checks are
   replaced by "Checking that you can open this sign-in scan…" and put
   back. A reader there loses focus and the place where they were reading:
   in the 35 seconds alone, focus fell to nothing twice, and a read of the
   whole page reached 15 of 120 pieces of text. Recommended: keep the page
   on screen while the same person is checked again, and hide it only when
   the check fails or finds someone else (what F45 now does for the pairing
   code). The cost: after a proxy switches people, the old page can stay on
   screen until the check answers, usually under a second. Or keep it as it
   is, for privacy (`useProtectedIdentityContext.ts`).
2. **Rule names on the sign-in issues.** The table shows code names such
   as "image-alt". Recommended: the server sends the same plain names as the
   Issues table ("Images have no alt text for screen readers"). That changes
   the sign-in issue index's answer.
3. **The top bar at 320 px.** "New scan" covers the end of the "axcess"
   logo, and the back link still cuts "Report #3" (round 3, question 3).
   Recommended: below about 360 px, "New scan" shows only its "+", with
   "New scan" kept as its text for screen readers (WCAG technique C7). That
   gives the logo and the back link about 90 px. Or move "New scan" into
   the side menu at that width.
4. **"Not checked" in Pages visited.** A page that answered with an error
   shows 0 occurrences, as if it was checked and passed. Recommended: "Not
   checked" for every page no check ran on, as for a page with no answer.
5. **What Axcess found contradicts itself.** For the same reports it says
   "Rule check (axe): 46 occurrences" and, in the estimate, "These reports
   have 3". Recommended: find out which count each uses and make them one,
   or say what each counts. Not a screen reader fault.
6. **"Open every group" renames itself.** It becomes "Close every group",
   and the first press says nothing else. Recommended: keep one name and
   say its state with `aria-expanded` (WAI-ARIA Authoring Practices,
   disclosure pattern); or say "All groups open." once.
7. **Coverage's 49 squares.** Each is a Tab stop. Recommended: one Tab stop
   for the grid, with the arrow keys moving between squares (WAI-ARIA
   Authoring Practices, grid pattern). Or keep them, since each opens its
   criterion.

## Round 4's questions, and what was built

The developer answered "all as recommended" (2026-12-10). Each was heard on
the build before and after, with the same keys (`before-r4q-answers`,
`before-r4q-answers7`; `after-r4q-answers`, `after-r4q-answers-more`,
`after-r4q-answers-narrow`, `after2-r4q-answers-pages`; steps
`4-answers*.txt`). The sign-in pages used stand-in answers, as in round 4.
The server's changes (2 and 5) were live in the old recording too; the old
screens ignore the new fields.

| No. | Question | Said before | Said after |
| --- | --- | --- | --- |
| 1 | The sign-in pages through the 15-second check | 35 seconds with focus on a control, on the sign-in scan, its issues and its manual checks: "Checking that you can open this sign-in scan…" twice, and focus on nothing each time. By heading, Orca went back to heading 1 halfway down the sign-in scan | Nothing in 35 seconds, and focus still on "Stop sign-in scan", "Record manual WCAG checks" and "Save result". By heading, every heading to the last, then "Wrapping to top" |
| 2 | Rule names on the sign-in issues | "Rule column header image-alt", "focus-trap" | "Rule column header Images have no alt text for screen readers (image-alt)", "Keyboard exit blocked in both directions (focus-trap)"; a rule with no plain name keeps its code: "sia-r62" |
| 3 | The top bar at 320 px | (Seen) "axces" cut by "New scan"; the back link "‹ Report" with the number cut | (Seen) "axcess" whole, "‹ Report #3" whole, "New scan" shows its "+" only. Said: "Start a new scan, link", as before |
| 4 | "Not checked" in Pages visited | A 404 page: "Issue occurrences column header 0", and 0 for images and page states | "Issue occurrences column header Not checked", and the same for the other two counts. The CSV download says "Not checked" too |
| 5 | The estimate's count | (Seen) "It needs at least 50 rule check (axe) occurrences. These reports have 3." under "Rule check (axe): 46 occurrences by type" | "It needs at least 50 rule check (axe) occurrences under the WCAG criteria it is built on: those where the rule check (axe) found at least 10% of the problems in Deque's audit study. These reports have 3 of them. Other rule check occurrences do not count toward it." The `axcess` command says the same |
| 6 | "Open every group" | First Return: nothing (the name changed to "Close every group"); second Return: "Open every group" | "Open every group, collapsed button"; Return: "expanded"; Return: "collapsed" |
| 7 | Coverage's squares | 53 Tabs from "Find a criterion" to "Details for developers", every square said on the way; the arrow keys only moved Orca's reading place | One Tab stop for each principle: "PERCEIVABLE · 20 criteria, table with 4 rows 5 columns, row 3, column 4, 1.4.3 AA. Contrast (Minimum). Axcess partly checks. toggle button pressed". Right: "column 5, 1.4.4 …"; Down: "row 4, 1.4.13 …"; Home, End, Ctrl+Home and Ctrl+End move along the row and to the ends; Return: "pressed, Showing 1.2.1 …"; Tab: "leaving table. OPERABLE · 17 criteria …" |

- **Question 1.** A repeat check for the same person now keeps the page, and
  its data, on screen (`mayShow` in `useProtectedIdentityContext.ts`); the
  first check after opening still shows "Checking…", and a check that fails
  hides the page at once. The screens' data queries follow the same flag:
  turned off and on at each repeat, Manual checks fetched again and showed
  "Loading manual checks…" in place of the page. The server checks the person
  on every request. Reports' own "Sign-in scans" list still hides itself at
  each repeat: it was not in the question (see "Questions after step 8").
- **Question 1, corrected.** Round 4 said a read of the whole sign-in page
  "reached 15 of 120 pieces of text" because of the check. That was wrong.
  "Read everything" stopped at "banner" on the sign-in scan and Manual checks
  on both builds (107 and 31 pieces not said), and on Manual checks with
  nothing on the page changing for 20 seconds (`probe-r4q-why2`). It is the
  stop at "banner" already listed under "Differences that are not ours".
- **Question 2.** The names come from the Issues table's own titles
  (`issues.list_issues`), so the two cannot differ. A sign-in scan saves fixed
  words in place of each occurrence's help and summary; a title built from
  them names nothing and is left out (`_plain_rule_titles`). The heard table
  used a stand-in answer, so the server's part is shown by its unit test only.
- **Question 4.** "Not checked" on one line in three columns pushed the table
  past 1280 px (seen in `after-r4q-answers`). It may now wrap, and the table
  fits again (`after2-r4q-answers-pages`).
- **Question 5.** The two counts cannot be made one: the estimate counts only
  axe occurrences under the criteria it divides by. The server now sends that
  floor (`rate_floor`), so the words cannot drift from the number.
- **Question 7.** One grid for each principle, not one for the map: a grid
  holds only rows, and each principle's heading sits between its squares. So
  the map is 4 Tab stops, not 1. Orca calls a grid a "table". In the first
  recording, one Left said nothing, though focus moved; played again
  (`again-r4q-gridagain`), and on a plain page with the same grid
  (`plain-r4q-plaingrid`), every Left was said. In that first recording
  every principle's Tab stop was its last square, and the Tabs into it said
  nothing: Orca's reading place had passed over the squares before the Tabs
  (Orca moves focus as it reads). Opened again, the Tab stop was the chosen
  square.

## Step 8: the tasks by ear

A fresh helper agent got only the keys it may press and Orca's words, from
`scripts/screen_reader/ear.py`, which plays keys on the hidden desktop and
prints what Orca said and nothing else: no screenshot, focus, control name
or page code. It was told to run nothing else and read no file; it had a
shell, so that rests on the instruction, and every key it pressed and every
word it heard is in `build/screen_reader/ear.log` (68 calls). Made-up data
(set `reports`); the scan was of the fixture site on this computer.

A first helper stopped after about 50 keys: the developer's own Orca was
switched on and ended the hidden one (`ear-1-orca-ended.log`). A second
helper did the three tasks from the start.

| Task | Result | Right? |
| --- | --- | --- |
| 1. The most important issue in the newest report of localhost:8794, and its pages | Report #4, "Some content sits outside any page region", 6 pages: Gallery, Fixture home, About, Contact, Deep, Deeper. About 70 keys | Yes: the first row of Issues' default order, and its 6 pages, as the data has them. It was "mostly sure": nothing said "most important"; it trusted "Recommended order" |
| 2. Mark one occurrence as fixed | Not done after about 150 keys. It looked on the issue type's pages table ("2 New", plain text), its screenshots, the Page inspector ("Review this element": three choices, none "fixed") and Page details ("New. No one has set a status for it in this report yet."), and came to believe a status cannot be changed | No. The status is changed only in "Rule check issues by WCAG criterion" and the older lists, reached from Issues through a filter. Nothing on the pages it reached says where (see "Questions after step 8", 1) |
| 3. Start a scan of localhost:8794 and say when it has finished | Report #8 started and ran: "75% checked: 6 of 8 pages found so far", "87% …"; then, unasked, "Loading issues… Accessibility issues page loaded" and "Pages visited: 8 of 8" | It ended, but nothing said so: the helper guessed from the page changing by itself (see "Questions after step 8", 2) |

What it heard that was wrong, checked against the log and the code:

| No. | Where | Heard | Kind | Cause | Now |
| --- | --- | --- | --- | --- | --- |
| F64 | New scan: the line under the address, as the address is typed | "Checking the address… Will scan", the address and the rest never said | Not said. Slows | Ours. The status's line changed from one text to words in a `strong` and a `span`, and Orca said only the first. A plain page did the same (`plain-step8-plainstatus`); with `aria-atomic` it said the whole line. The first address also turned the line from an inline block to a flex box, a new object that Orca skips | `StatusMessage` says `aria-atomic="true"`; the empty line is a flex box too. "Will scan localhost/ and every page under it.", "Will scan example.edu/section/ and every page under it. Axcess added a slash (/) …" (`after2-s8-status`). Round 2's Issues part replayed: its status messages said the same (`after-s8-issues`) |

Heard, and left as they are (not faults of ours, or not clear ones):

- Opening "Open latest scan" said "Scan status page loaded | Accessibility
  issues page loaded": the link goes to the report's address, which hands
  over to Issues, and both are announced. Minor; open.
- Page details: "Occurrence 25: Document should have one main landmark |
  Document should have one main landmark | heading 3". The card's name
  (`aria-label`, said when focus jumps to it) and its heading say the rule
  twice. Minor; open.
- Page details names an occurrence by axe's own words ("Document should have
  one main landmark"); Issues calls the same rule "The page has no main
  content region". See "Questions after step 8", 4.
- New scan: "What this scan will do" says "Website: localhost/" for
  `localhost:8794`. That is what the scan does: its scope compares host
  names and not ports (`url_policy.build_scope`). See "Questions after step
  8", 3.
- The Issues page has no heading over its table; `h` reaches only the
  sections around it (`t` reaches the table). See "Questions after step 8", 5.
- Reading Reports line by line, each row is read twice, once as its expand
  button with every cell, then as the cells and links; "Open latest scan" /
  "of http://…" and "gallery.ht" / "ml" come on two lines; Orca's "where am
  I" reads the top of the page. Browse mode reading a table line by line;
  not tried on a plain page.
- The first helper heard "Open latest scanof http://localhost:8794" (no
  space): words in two parts run together, already listed under
  "Differences that are not ours". The second helper heard it with the
  space.
- The helper typed into the address box while it meant Orca's keys ("1",
  "8bbbbbb"): focus goes into the box, in focus mode, when New scan opens.
  That is the field's purpose; Orca said "Focus mode".

## Questions after step 8

Asked once, at the end of step 8. The first option is the one recommended.

1. **Where a status is changed.** The task "mark one occurrence as fixed"
   failed: the issue type's pages, its screenshots, Page details and the
   Page inspector show the status ("New") and nothing says where to change
   it. It is changed only in "Rule check issues by WCAG criterion" and the
   older lists, reached from Issues through a filter. Recommended: on Page
   details, the status of each occurrence is the same status menu as on one
   finding's page (one control for the job, where the occurrence is). Or a
   link beside each status: "Change the status in Rule check issues".
   A sighted person meets the same gap.
2. **When a scan ends.** The progress page hands over to Issues, and Orca
   says only "Loading issues… Accessibility issues page loaded". Recommended:
   say it once, as a status on Issues: "Scan finished: 8 pages checked."
   Or put it in the page's announcement ("Scan finished, Issues page
   loaded").
3. **"Website: localhost/" for localhost:8794.** The scan's scope compares
   host names, not ports, so the summary is right, but it reads as if the
   port was dropped. Recommended: keep the scope, and say it: "localhost,
   any port". Or keep it as it is. (Uncommitted changes to `url_policy.py`
   appeared in the working folder during this step; they were left alone.)
4. **An occurrence's name.** Page details uses axe's own words ("Document
   should have one main landmark"); Issues calls the rule "The page has no
   main content region". Recommended: Page details uses the Issues title,
   as the sign-in issues now do. SC 3.2.4 Consistent Identification.
5. **A heading over the Issues table.** `h` on Issues reaches only the
   sections around the table. Recommended: a heading "Issue types" over the
   table (visible), so the main list can be reached by heading.
6. **Reports' "Sign-in scans".** The list still hides itself at each repeat
   of the 15-second check (round 4's questions, 1 covered only the sign-in
   pages). Recommended: the same rule there (`mayShow`).

## Tests

Written for the fixes, and **not run**: `tests/ui/test_screen_reader_pass.py`
(58 tests; 12 are round 4's, and the last 7 its questions'), and changes in:

- round 1: `test_reports_table.py`, `test_accessibility_axe.py`,
  `test_control_label_case.py`, `test_sidebar_shortcut.py`,
  `test_new_scan_form.py`, `test_new_scan_sign_in.py` and
  `test_new_scan_google_sign_in.py`, all in `tests/ui`
- round 2: `test_tracker_selection.py`, `test_report_workflow.py`,
  `test_accessibility_axe.py`, `test_documents_route.py`,
  `test_reports_table.py`, and the helpers `_paging.py` and
  `_seed_evidence.py`
- round 2's questions: `tests/ui/golden/api_contract.json` (the criterion's
  own counts)
- round 3's questions: 5 tests at the end of `test_screen_reader_pass.py`
  (a page that did not load, Page details' title, the narrow back link,
  "Loaded at", the database note), and changed titles and names in
  `test_screen_reader_pass.py`, `test_documents_route.py` and
  `test_fix_suggestion_ui.py`
- round 3: `test_fix_suggestion_ui.py` (a saved suggestion is not said on
  opening; refused feedback keeps focus; the status test no longer asks for
  `aria-live` on the status) and `test_inspector_stepping.py` (focus stays on
  "Next element" at the last element)

- round 4: in `test_screen_reader_pass.py`, the sign-in pages that cannot
  open, "Not in your filter", "Reports to count" keeping focus, the sign-in
  pages saying only news, a sign-in action that fails, the 320 px tab fill,
  the pairing code through the identity check, and the progress card;
  `test_compare_side_by_side.py` (the list of reports failing, the settings'
  plain names); `test_export_panel.py` (the copy brief's description, the
  panel at 320 px); `test_ai_setup_page.py` (a size named by its title,
  "Keep them" returning focus)

- round 4's questions: 7 tests at the end of `test_screen_reader_pass.py`
  (a sign-in page through a repeat check and a failed one, plain rule
  names, the top bar at 320 and 400 px, "Not checked" for a 404 page, the
  estimate's words, "Open every group", the grid's Tab stops and arrow
  keys); `tests/unit/test_protected_issue_titles.py` (the sign-in titles);
  `rate_floor` in `tests/unit/test_issue_share.py`; "Not checked" for an
  error page in `tests/unit/test_pages_csv.py` and
  `tests/ui/test_pages_visited_route.py`; `rate_floor` in
  `tests/ui/golden/api_contract.json`

Lint, type checks and the frontend build pass.
There is no test for the other buttons that now use `busy`, beyond Delete,
and none for F62 (a saved page state's line): no test helper makes a saved
page state with an issue type that marks no element.

## How the listening went wrong

- For Reports' page numbers, empty, error and loading states, Orca's words
  were read before the pictures. Everywhere else the pictures came first.
- The hidden browser once opened the project's own public site from a link on
  About. Outside addresses are now blocked in it.
- One part was recorded as silence because the person's own Orca was switched
  on, which ends the hidden one. It was played again, and the script now stops.
- There is no recording of the old build for "stopping a scan" or for Reports
  with page numbers. No fix depends on them.
- Round 2's first fixed build was heard, and two of its own fixes were wrong:
  clearing a search said nothing, and the landmark key stopped on a hidden
  message before the card. Both were put right and heard again (`after3-r2`).
- Some of round 2's steps did not find their control on the old build, so the
  old build has three sets of recordings (`before-r2`, `before2-r2`,
  `before3-r2`).
- Round 2's made-up report does not fill the "Issue occurrences (axe)" number,
  which shows 0. That is the data, not a fault.
- **Round 3: one page loaded from outside this computer.** A step opened the
  Page inspector for a made-up page with no saved copy (report 1, page 1).
  The Axcess server then loaded the live page, `http://example.com/`, and
  showed it ("A copy Axcess loaded from the live site just now"). It was an
  outside request that the developer had not approved. The step was removed;
  the inspector is now played only on report 3, whose pages are on this
  computer. That is also why "a saved copy that is missing" is not covered.
- Round 3's first steps did not find some controls (a menu that is a group
  of buttons, a button called "Helpful" and not "Yes", the inspector's
  sections in another order). Return was then pressed on whatever had focus.
  The old build was recorded again with corrected steps (`before2-r3-*`)
  before anything was built.
- For Page details, Pages visited and the suggestions, Orca's words were read
  before the screenshots on the old build (the run was still going); the
  screenshots were then looked at and agreed with the words. Everywhere else
  the screenshots came first.
- In the first suggestion recording Orca read the whole page as it opened,
  then said nothing on Tab, on both builds. It was played again from the top
  of the page (`suggest-again`).
- **Round 4.** The first steps for Compare, Settings, deleting, the sign-in
  pages, page states and AI did not find some controls (radio buttons in
  Browse mode, where the arrow keys only move the reading place; names that
  did not match). The script gained `focusmode`, `answer` for one method,
  and focus inside a frame, and the old build was recorded again
  (`before2-r4-*`) before anything was built.
- Round 4: Coverage's steps named four controls by words that are not at
  the start of their names, and chose a report with no occurrences, which
  has no "Group by". The controls were still reached by Tab on the way.
- Round 4: on the fixed build, the sign-in part waited 74 minutes on the
  browser's "Stop this sign-in scan?" question. The first Return stopped
  the scan with no question heard (not understood; perhaps the key was
  repeated and accepted the question), and the stand-in answer kept the
  page at "Sign-in needed", so the second Return asked again. The question was closed with
  Escape in the hidden desktop, and the part went on.
- Round 4: Settings, opened as the first page of a fresh hidden desktop,
  was silent in two of four runs (see "Differences that are not ours").
  Settings was counted from the old build's run in which Orca spoke
  (`before3-r4-settings`); round 4 changed no Settings code.
- Round 4: the screenshots of Coverage, Settings and the deletion part were
  looked at after their words, on the old build, while the run went on.
- Round 4's questions: the step "tab-to For example" never found the
  search box, whose name is "Find a criterion" ("For example" is its
  placeholder). Question 7 was played again alone on the old build
  (`before-r4q-answers7`) before anything was built.
- Round 4's questions: the estimate's sentence (5) was not reached by
  reading everything on either build (the stop at "banner"). The old
  build's words were seen, not heard; the fixed build's were heard by
  heading and Down (`after-r4q-answers-more`).
- **The desktop window would not start.** Its backend applies the database
  updates (migrations) as it starts, and stopped at "table scans already
  exists": the made-up app runs each update's SQL itself. The script now
  records them as applied in the window's copy. Resizing also failed
  (Electron has no "Browser" commands for a page); the script now sizes the
  window with xdotool.
- **The desktop window was mostly silent.** On Issues, Orca said nothing on
  200 of 228 Tabs. It happened after Orca read the whole page as it opened
  while the app was still filling it; a plain page in the window was said in
  full (`d-plain-plain`). The script now presses Control after each opening
  in the window, and the same part said all 213 Tabs.
- In the desktop window, Orca said "Focus mode is sticky" at the first
  opening of some parts. Its reading keys (H, M, F, Ctrl+Home) then said
  nothing on One image and at the start of the frame. Tab and the arrow keys
  were said. Not understood, and not tried on a plain page.
