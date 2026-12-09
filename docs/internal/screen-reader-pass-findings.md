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
- **Done (2026-12-09):** round 2's ten questions, answered "as recommended"
  by the developer, built and heard (see "Round 2's questions").
- **In progress (2026-12-09): round 3 (step 6).** Every part is heard on the
  old build (`before-r3-*`, and with corrected steps `before2-r3-*`). The
  fixes are in the source and **not yet built**. Next: `make
  frontend-build`, then `scripts/screen_reader/round.sh after-r3 3`, and
  compare.
- **Not done:** the tests for the fixes are written and have **not been run**.
- **To play a part again:** `scripts/screen_reader/round.sh NAME 3 documents`.
  The words go to `build/screen_reader/NAME-documents/record.md`. `build/` is
  not in git, so the recordings are only on the computer that made them.
  Round 2's old build: `before-r2-*`, `before2-r2-*`, `before3-r2-*`. The
  fixed build: `after3-r2-*`. After the last change (F32): `after4-r2-*`,
  `after6-r2-inside`, and for Reports `after4-r1-*` and `after5-r1-*`.
- **Do not build while a part is playing.** The app serves the built files.
- **Do not switch on your own Orca while a part is playing.** Your Orca ends
  the hidden one. The script then stops and says so.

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

Rounds 3 and 4: nothing listened to yet. Their pages and states are in
[the list](screen-reader-pass-states.md).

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
- **A question for round 4.** On a server with sign-in scans switched on, the
  list of sign-in scans in Reports, and the sign-in report pages, are taken
  away and put back every 15 seconds while Axcess checks who is signed in. A
  reader there can lose focus. It is on purpose, for privacy (a comment in
  `useProtectedIdentityContext.ts`), so it was not changed. The "Axcess could
  not confirm your access" card does the same.
- For later rounds: the sign-in report pages (`ProtectedManualChecks`,
  `ProtectedIssueIndex`, `ProtectedCompanion`) still show an error as one
  sentence. Use `ReportUnavailable`. `ProtectedCompanion` still has raw dates
  on hover. Use `exactTime`.
- For later rounds: buttons that are still `disabled` while they wait, in
  `ProtectedManualChecks`, `AiSetup`, `ProtectedCompanion` and
  `FixSuggestion`. Use `busy` (F17).
- For round 3: Documents still says its order from a message of its own that
  stays on the page. Use `ChangeMessage` (F5). Pages visited and Images got the
  new shared table messages, and Compare (round 4) too. They have **not been
  heard** since.
- "Clear filters" says the Filter button's old name first: "Filter images 1
  active, … Filter images". Focus moves in the same moment as the count goes.
- The list of all images draws only the rows near the screen when there are
  many (up to 200 a page). A screen reader may then count too few rows. Not
  heard: the made-up report has 14.
- On a column with a "?", moving cell by cell along the header row says only
  the column's name, and not its two buttons. Tab and reading still reach them.
  Every row below is shorter for it (F29).

## Round 2's questions

Each changes visible words, the layout, or something decided before. Nothing
here is built.

1. **A group's status that was not saved.** The message is the server's own
   words ("Made-up failure."). Say "The status was not changed. Try again.
   Details: …", as Delete does? *Recommended.*
2. **After a cancelled change**, "Status changed for 10" from the change before
   is still beside the button. Take it away when a new change starts?
   *Recommended.*
3. **Filtering rule checks by rule or images by group.** The line says "12 issue
   types." before and after, so nothing is said when the number is the same. Say
   "12 issue types with the status Reviewing."? *Recommended.*
4. **The status filter on one WCAG criterion** shows counts for every criterion
   ("Reviewing 30" leads to 8 occurrences). Count only this criterion, or leave
   the counts out? *Recommended: count only this criterion.*
5. **After "Delete report" on Issues**, Reports opens and nothing says that the
   report is gone. Show and say "Report #1 deleted", as the Reports table does?
   *Recommended.*
6. **Page names.** Every issue type's window is called "Issue evidence", its
   pages "Pages with this issue type", and its screenshots "Issue screenshots".
   Put the issue type first ("Images have no alt text for screen readers,
   Issue evidence")? *Recommended (SC 2.4.2).*
7. **"Or press a number key: 0 New, 1 Reviewing…"** does not work while a screen
   reader is in Browse mode, where digits go to headings. Leave the keys and add
   "With a screen reader, use the menu."? *Recommended.*
8. **Focus ring on a group's card** (images by group, rule checks by rule): the
   card cuts it off, on the old build too. Draw it inside the card?
   *Recommended (SC 2.4.7).*
9. **Pages with no title** are all links called "Untitled". Add the end of the
   address ("Untitled, /products/3")? *Recommended (SC 2.4.4).*
10. **While an issue type loads**, its heading is a code name
    ("axe:image-alt"). Show "Loading this issue type…" instead? *Recommended.*

**Words that did change**, because a failure was shown as something else (F27):
Issues, the lists of images and rule checks, one image and Product roadmap now
show the card that round 1 made for reports. New titles are "Image not found"
and "The product roadmap could not load".

## Tests

Written for the fixes, and **not run**: `tests/ui/test_screen_reader_pass.py`
(new, 27 tests: 18 for round 1, 9 for round 2), and changes in:

- round 1: `test_reports_table.py`, `test_accessibility_axe.py`,
  `test_control_label_case.py`, `test_sidebar_shortcut.py`,
  `test_new_scan_form.py`, `test_new_scan_sign_in.py` and
  `test_new_scan_google_sign_in.py`, all in `tests/ui`
- round 2: `test_tracker_selection.py`, `test_report_workflow.py`,
  `test_accessibility_axe.py`, `test_documents_route.py`,
  `test_reports_table.py`, and the helpers `_paging.py` and
  `_seed_evidence.py`

Lint, type checks and the frontend
build pass.
There is no test for the other buttons that now use `busy`, beyond Delete.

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
