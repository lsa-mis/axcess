# Listening to Axcess with a screen reader: plan

Drafted 2026-12-08. Steps 1 to 9 are done (2026-12-10); the results are in
[screen-reader-pass-findings.md](screen-reader-pass-findings.md), which also
says where to go on. The status of each step is in the table at the end;
update it as you go.

## Goal

Run the Orca screen reader on the Axcess app, record what it says, and
compare that with what a sighted person gets from the same screen. Fix the
differences that matter, then listen again to show each fix works. Do this
before asking a screen reader user to try Axcess, so that their time goes on
what only they can tell us.

**This is a full audit, not a sample** (the developer, 2026-12-08): the agent
listens to every page and every control, in every state it can be put in.
"Every" is counted against a list, not claimed; see "Covering everything".

## Why do it, and what it cannot show

The automated checks (axe, Alfa, `tests/ui/`) read the page's code. None of
them hears the result. The October audit
([wcag-aaa-audit-2026-10.md](wcag-aaa-audit-2026-10.md)) says "no one has yet
used the app with a screen reader". This pass should catch:

- something shown but never spoken (a chip, an icon, a count, a colour);
- something spoken that makes no sense, or is said twice;
- a change on the screen with no announcement, or with far too many;
- focus that lands nowhere useful after an action;
- a reading order that does not match the layout.

It cannot show:

- **That Axcess is easy to use with a screen reader.** The listener is an AI
  agent reading a text record. It does not get tired, lost or annoyed. Only
  people who use a screen reader every day can judge that.
- **How it sounds.** The record is the text Orca sends to the speech engine.
  Pronunciation, pace and interruptions are not judged.
- **What other screen readers say.** Orca runs on Linux. NVDA, JAWS, Narrator
  and VoiceOver differ, and braille is not covered.
- **That Axcess meets WCAG.** Never report it that way.

## What is known, and what is not

Checked on 2026-12-08 by reading files, before Orca was started:

- The host (Fedora Silverblue, GNOME on Wayland) has Orca 50.3. The container
  this repo is developed in (Arch) does not; its package list has Orca 51.2.
- In 50.3, `orca --debug --debug-file=FILE` writes a log, and each spoken
  phrase is a line with `SPEECH OUTPUT: '...'` (`orca/speech.py`).
- Orca can be driven over D-Bus (`org.gnome.Orca.Service`): say all, next
  heading, next landmark, move in a table, and others.
- The container has `dbus-run-session`, the AT-SPI programs and
  `espeak-ng`, and Playwright's Chromium. It has no `Xvfb`, `xdotool` or
  window manager.

Found out in step 1:

- Orca, Chromium and a hidden display work together in this container.
- Orca 51.2 writes the same `SPEECH OUTPUT` lines, but not for "read
  everything". The script reads the `SPEECH DISPATCHER: Speaking` lines, which
  have both.
- Keys sent by `xdotool` reach Orca's own commands.
- "Read everything" goes on only when the speech engine says each phrase has
  ended, and the stock silent engines do not. The script brings its own.
- When a person switches on their own Orca, it ends the hidden one.

## Setup: a hidden desktop, never the person's own

Everything runs in the container, inside its own display and its own message
bus:

```text
dbus-run-session                 its own message bus, settings and AT-SPI
  Xvfb + openbox                 a hidden display with a window manager
    speech-dispatcher (dummy)    makes no sound
    orca --debug --debug-file    the record of what was said
    Chromium, not headless       the Axcess app, on made-up data
    xdotool                      real key presses
```

- **Do not start, stop or change Orca on the host**, and do not join the
  person's own message bus or display. Orca there would talk over their work
  and could change their settings. Give the hidden desktop its own
  `HOME`, `XDG_CONFIG_HOME`, `XDG_RUNTIME_DIR` and `DISPLAY`, and unset
  `WAYLAND_DISPLAY`.
- **Packages needed in the container** (ask before installing): `orca`,
  `speech-dispatcher`, `xorg-server-xvfb`, `openbox`, `xdotool`. Show what
  `pacman` will install first. If it wants to upgrade other packages, stop
  and ask.
- **Made-up data only.** Use a scratch data folder (`AUDIT_DATA_DIR`,
  `AUDIT_DB_PATH`, `AUDIT_BLOB_DIR`, `AUDIT_LOG_DIR`) and a port other than
  8765. Never use `data/audit.db`: the log records every word on the screen.
  Seed it as `tests/ui/conftest.py` does, and add one report made by scanning
  the pages in `tests/fixtures/site`, served on this computer.
- **Use real keys for the main record.** A D-Bus command can work where the
  key a person presses does not. Use D-Bus only where a key cannot be sent,
  and say so in the record.
- **Keep the tool small**: one script in `scripts/screen_reader/` that starts
  the hidden desktop, plays a list of keys, and writes for each key what was
  said, what has focus, and a screenshot. Its output goes in `build/`, which
  is not committed.

## How to compare

For each screen, in this order. The order matters: an agent that has read the
page's code will "hear" things that were not said.

1. **Look first.** From the screenshots alone, write what a sighted person
   learns and can do. Do this for every page and state, and again after each
   control is used. Scroll, so that the whole page is seen. Write down:
   - the text, numbers and pictures, and what each picture or chart tells;
   - what is said without words: colour, icons, size, position, grouping,
     and what stands out first;
   - each control: what it seems to do, and its state (chosen, open, sorted,
     not available);
   - what changed after an action, and where on the page it changed.
2. **Listen.** Record Orca in four ways:
   - read the whole screen from the top;
   - move by heading, by landmark, and by form field;
   - press Tab through every control;
   - in a table, move by cell across a row and down a column.
3. **Do the screen's main task** with keys only, such as filtering issues or
   changing a status. Record every announcement from the key press until the
   screen has settled.
4. **Compare** the two lists. Put each difference in the findings table:

| Field | Content |
| --- | --- |
| Screen and step | The address, the state, and the keys pressed. |
| Shown | What a sighted person gets. |
| Said | Orca's exact words, or "nothing". |
| Kind | Not said, wrong, said twice, too much, wrong order, or lost focus. |
| Effect | Blocks the task, slows it, or minor. |
| Cause | Our markup, Orca, or Chromium, with the evidence. |
| Standard | The WCAG criterion, if one applies. Otherwise "usability". |

Not every difference is a fault. Decoration should stay silent, and
screen-reader-only text is there on purpose. Read the rationale comment beside
the code before calling something wrong.

## Covering everything

Make the list before listening, and let the script fill it in.

1. **Every page.** Take the routes from `src/audit/web/frontend/src/App.tsx`.
   Each one is listened to, or listed with the reason it was not (an old
   address that only redirects, for example).
2. **Every state of a page.** Loading, empty, one item, many items, an error,
   a filter with no results; a report that completed, was stopped, or failed;
   AI features on, off and removed; light and dark only where words differ.
   Make each state with seeded data or a stand-in server answer.
3. **Every control.** On each page and state, the script lists every link,
   button, field, menu, tab, checkbox, sortable header and expandable section
   from Chromium's accessibility tree, including those that appear only after
   another one is opened. For each, record what Orca says:
   - on reaching it with Tab, and on reaching it by reading;
   - its state (pressed, expanded, chosen, sorted, not available);
   - on using it, and what is said after that;
   - when it is closed or undone, and where focus goes.
4. **Every piece of content.** Headings, text, tables (each column of the
   first rows, and one full table), images, status messages and charts. Text
   that is shown and never spoken is found by comparing the visible text with
   the whole-page recording.

The result is a coverage table: page, state, controls found, controls heard,
and what was left out with the reason. A round is finished when found equals
heard plus left out. Repeats count once when they are the same component with
the same job (the 50 rows of one table): listen to the first, the last and one
with unusual content, and say so.

Controls that do something lasting are used too, on the scratch data only:
delete a report, stop a scan, remove AI features. Controls that reach outside
this computer (download a model, sign in, scan an outside site, open a web
link) are listened to but not used, unless a local stand-in answers.

The script's list must not be shown to the agent that does "Look first" until
it has written down what it sees.

### Order

Follow a person's work. Finish a round, with its fixes, before the next: a
fault in a shared component is then fixed before it is heard 30 more times.

| Round | Pages | Listen most closely for |
| --- | --- | --- |
| 1. The frame, and reaching a report | Side menu, top bar, search palette, skip link, Reports, New scan (wrong input too), sign-in steps, a running scan, a report's overview | Page title and focus after moving to a new page; error messages; how often progress speaks |
| 2. Work through issues | Issues, one issue type, its pages and screenshots, the older findings and accessibility lists, one finding, Tracking, changing one or many statuses, filters, page numbers | Table headers with each cell; sort order; the result count after a filter; confirmation of a change |
| 3. See the evidence | Pages visited, Page details, the Page inspector, Images, one image, Documents, one document | Going into and out of the saved copy of a page; whether a screenshot's meaning is in words |
| 4. Everything else | Compare, What changed, What Axcess checks (both views), Settings, AI setup, the AI welcome, About, Not found, export, delete, the signed-in report pages | Dialogs; what is said before something is deleted |

In each round, also do the pages at 320 px wide where the controls differ,
such as the menu. After round 4, repeat the frame and round 2 in the desktop
app's own window (Electron), because it is what people install.

This is a long job. Keep it in pieces: one round for each session, with the
findings and coverage tables in files, so that a new session starts from them
and not from a long conversation.

## How to fix

1. **Find the cause before changing anything.** Compare with what the page
   gives the screen reader (Chromium's accessibility tree). If the tree is
   right and Orca says it oddly, record it as an Orca difference and change
   nothing. Never bend the markup to suit one screen reader: it can make
   another one worse.
2. **Native HTML and better words before ARIA** (AGENTS.md). Fix the shared
   component, not one screen's copy of it.
3. **Fix without asking** when the fault is clear and the change keeps what
   the screen shows and how it works. **Ask first** when it changes the
   layout, visible words, or a decision recorded in a rationale comment.
   Collect those questions and ask them once per round.
4. **Listen again with the same keys.** Keep the words from before and after
   in the findings table. A fix with no second recording is not done. Also
   replay the screens that use the same component.
5. **Add a test** in `tests/ui/` for the cause: the accessible name, the live
   region's text, where focus goes. Orca does not run in CI. Follow
   AGENTS.md on when tests may be run, and say plainly which have not been.
6. **Write a rationale comment** where a design choice was made. One commit
   for each fault or small group with one cause.

## Last check: do the task by ear

After the rounds, give one fresh helper agent only the keys it may press and
Orca's words. It gets no screenshot, page code or repo. Ask it to do three
tasks: find the most important issue in a report and say which pages have it;
mark one occurrence as fixed; start a scan and say when it has finished.
Where it gets stuck or believes something untrue is a finding.

This is still not a user test. It only checks that the words are enough.

## Then a person

When this is done, hand over to a screen reader user with:

- the tasks, not instructions on which keys to press;
- the known Orca differences and the faults left open;
- a note that Orca was the only screen reader tried, and only by an agent.

Before that, someone should spend half an hour with NVDA on Windows on round
2's task, because most of what differs between screen readers will show there.

## Steps

| Step | Done when | Status |
| --- | --- | --- |
| 1. Prove the setup | Orca reads a ten-line test page in the hidden desktop, and the record shows the heading, a button and a live region change. If it does not work after a fair try, stop and report why. | Done 2026-12-08 |
| 2. The script | On the Reports page it lists every control, plays the keys, and writes words, focus and a screenshot for each. Two runs give the same words. | Done 2026-12-08: `listen.py` and `round.sh`. 4 of 736 lines differed, in timing only |
| 3. The list | Every page and state is in the coverage table, with a way to make each state. | Done 2026-12-08: [the list](screen-reader-pass-states.md), read from the code |
| 4. Round 1 | Found equals heard plus left out; compared, fixed, and heard again. | Done 2026-12-08: 208 found, 200 heard, 8 left out. The questions are answered, built and heard. The tests are not run |
| 5. Round 2 | The same. | Done 2026-12-08: 233 found, 233 heard. 12 faults fixed and heard again (F32 seen, not heard). Questions for the developer are in the findings. The tests are not run |
| 6. Round 3 | The same. | Done 2026-12-09: 770 found, 770 heard. 11 faults fixed and heard again. Round 2's questions built and heard. Questions for the developer are in the findings. The tests are not run |
| 7. Round 4, and the desktop window | The same. | Done 2026-12-09. Round 4: 639 found, 639 heard; 19 faults fixed (F44 to F62) and heard again. The desktop window: 767 found, 767 heard; 1 fault (F63) fixed and heard again. Round 3's questions built and heard first. Seven questions for the developer are in the findings; answered "all as recommended", built and heard 2026-12-10. The tests are not run |
| 8. The task by ear | Three tasks tried; what was found is fixed or listed. | Done 2026-12-10: task 1 right, task 2 not done, task 3 done but its end not said. F64 fixed and heard again; the rest listed, six questions for the developer. The test is not run |
| 9. Hand over | `docs/internal/screen-reader-pass-findings.md` has the findings and the coverage table, with what was not covered. | Done 2026-12-10: "Hand-over" in the findings |

## With the redesign, and its tests (2026-12-17)

The `ui-overhaul` branch (the redesign, with `main`, `code-refactor` and
`visible-browser-minimize`) is merged into this one, so this branch holds both.
`ui-overhaul` does not hold this branch's work. Fixes that belong to this
branch, made after the two met:

- Manual checks for a sign-in scan keep results that are chosen but not saved.
- Issues of a sign-in scan stay on view when they are asked for again.
- Reports has no empty gap over its table. The line that says "Report #12
  deleted." left it.
- Search opens each time it is pressed.
- 13 UI tests match what this branch changed. The steps above say "the tests are
  not run": they are now, and none of the 13 was a fault in the app.

The whole UI set (1,244) and every unit test (3,167) passed on 2026-12-17 on the
same app code, when `ui-overhaul` held both branches. Run on this branch since:
every unit test, and the UI tests of this branch, of dialogs, of downloads and
of the routes. All passed. Not done: Orca on the redesigned screens. What was
heard in the rounds above was the screens before the redesign.

### The page inspector's bars and the breadcrumb, merged in (2026-12-17)

`ui-overhaul` was merged in again, up to `aa3af789`: the page inspector's
calmer bars, the View bar as it was without its line of text, and the
breadcrumb that names the site before the report. The breadcrumb was the one
conflict: wide screens follow `ui-overhaul`, and phones keep this branch's
short back link. On the merged tree: 3,166 unit tests and 1,243 UI tests
passed; one UI test failed, the API's recorded shape, which lacked the
report's site address. It was fixed on `ui-overhaul` and passes here.
Still not done: Orca on the redesigned screens.

### The document limit, the Checks parts, one scroll bar and two tables, merged in (2026-12-18)

`ui-overhaul` was merged in again, up to `a5421a52`: the document limit in New
scan, Checks in three parts with headings, one scroll bar style, the Reports
table's columns kept from page to page, and the Images table's two text
columns at the same width. Nine files had conflicts. Where the two branches
disagreed, this branch's screen reader decisions were kept:

- New scan's settings section stays a plain box (not a fieldset), and the
  Checks parts are headings only (`SettingsSection`), not fieldsets with the
  heading in their legend as on `ui-overhaul`, which Orca would likely read
  as "Standard, panel" and then "Standard, heading level 3". Not yet heard
  with Orca.
- The summary says "Maximum documents to download is empty" for an empty
  box, as it does for the page limits, not "?".
- The Reports row's shown address stays hidden from screen readers, now in
  the name block the row and its sizing row share; Continue scan keeps `busy`.
- The form's error box is the named group, so the document limit's UI test
  looks for it by that name.

On the merged tree: 3,185 unit tests, the 138 route tests, and the New scan
form and Reports table UI tests (57) passed, after that one test was fixed.
`make lint`, `make typecheck` and the build pass. Still not done: Orca on
the redesigned screens.

### The page inspector's two views, merged in (2026-12-18)

`ui-overhaul` was merged in again, up to `4a62d62e`, with no conflicts. What
it changes for a screen reader in the page inspector:

- The drawer row (Issue guidance, Scan evidence, AI analysis assistant,
  Manual review, Element information) is in HTML view too, at the top of its
  card, and both views are on one flagged element, so Manual review and
  Element information are about the element the code shows. The buttons'
  names did not change: each has an icon before its words, hidden from
  screen readers.
- In HTML view, Previous element, Next element and Copy page code are in the
  View bar, as Page view's are. Tab from them reaches the drawer row, then
  the code, the same order as Page view (row, then the copy).
- While HTML view shows, Page view's panel stays laid out behind it, `inert`
  and invisible, instead of `hidden`: its region is not in the accessibility
  tree and nothing in it takes focus.
- HTML view's bar no longer says "Page code (DOM), as the browser built it"
  or how many elements are marked; the code's name is still "Page code
  (DOM)".

This branch's Previous and Next stay focusable at either end (`busy`), which
`ui-overhaul` does not have yet.

On the merged tree: 3,185 unit tests, and 295 UI tests (every inspector test,
the page inspector, routes, axe and control wording) passed. `make lint`,
`make typecheck` and the build pass. Not yet heard with Orca.
