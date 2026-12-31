# Changelog

Notable changes to Axcess, newest first. Versions are semver: the team
chooses the release line (now 0.2), and each desktop release published from
`main` counts up the last part, 0.2.0, 0.2.1 and on. Earlier previews were
numbered `0.1.<run number>` (to 0.1.34), then 0.60 to 0.63, one step per
merge.

## Unreleased

### Security

- **Update Axcess soon.** Version 0.2.14 and older open websites in an old scan
  browser, Chromium 145. Attackers already use nine security flaws that only
  later versions fix. One of them, in Brotli, was also in the program that
  downloads pages, images and documents. The scan browser is now Chromium 161.
  If you run Axcess from source, run `make setup` once to get it.
- Many packages in Axcess are newer, among them Electron, Pillow (which opens
  images) and React Router. The old ones had known problems, some rated
  critical.
- Websites open in your browser can no longer give commands to Axcess, such as
  starting a scan or deleting a report.
- Someone signed in to the same computer with another account can no longer open
  your Axcess. Each start makes a key that only your account can read. On Windows,
  the zip and a copy from source are as private as the folder they are in. If you
  run Axcess from source, use the link that `make run` prints, or
  `uv run axcess open`. The address alone now says "Axcess did not open".
- A file that a scanned site sent as an image can no longer run as a page in
  Axcess. Opened by its own address, a drawing (SVG) or a file that is not an
  image is downloaded instead.
- When you scan a public website, Axcess no longer loads addresses on your own
  network that the site names, so they stay out of the report. A site that
  changes where its name leads in the middle of a scan (DNS rebinding) can still
  get past this. A scan that starts on your own network works as before.
- A user name and password in a start address, as in
  `https://name:password@example.edu`, are no longer saved. Axcess keeps them in
  memory while it scans, and takes them out of older reports. Such a report can
  have fewer pages after that. It could hold a page twice, with and without the
  password, and Axcess keeps one of them.
- A sign-in scan no longer writes a page's address to its log when the motion check
  fails there. The other checks never did.

### Added

- The `axcess` command does in a terminal what the app window does, such as scan
  a site, change a status and save an export. In the desktop app, turn it on in
  Settings, under **Command and AI agents**. `axcess --help` lists all it can do.
- AI agents can use Axcess too, with `axcess mcp`. Type it in a terminal to see
  the line to give your agent. An agent may send what it reads to the company
  that runs it. Reports made with a sign-in stay closed to the command and to
  agents until you allow it, in the same place in Settings.
- Settings, **Workspace**: **Open first in the page inspector** chooses what
  is open above every page you inspect, such as **Manual review**. It starts
  as **Last one used**, which works as before.
- New scan: a website address can name several sites, with `*`, `?` or `[12]`.
  `*.bus.umich.edu` scans bus.umich.edu and every site under it that a scanned
  page links to. An address such as `bus*.umich.edu` names no one site to begin
  at, so Axcess asks for **Site to start at**. The organization's name must be
  written out: `bus*` and `*.edu` are refused.
- Scans wait for a lost internet connection. The scan shows **Waiting for
  connection** and checks every 10 seconds whether the site answers. Then it goes
  on by itself, and loads again the pages, images and documents that were cut off.
  Before, it listed every page it tried as one that could not be loaded. In one
  real scan that was 508 pages in 7 minutes. A scan of a site on your own network
  does not wait.
- Axcess keeps a record of each change, export and refused request, in
  `security-events.jsonl` in its log folder. Each line says when it was and what
  asked for it: the app window, the `axcess` command, an AI agent or another
  program. It holds no codes, typed reasons or page text. Only your account can
  read it. On Windows, the zip and a copy from source are as private as the folder
  they are in.
- New scan: **Let the buttons it presses send anything**, under **Open
  menus, tabs, and pop-up windows (Click-Through)**, reaches what opens only
  after a button sends something, such as an online homework after "Launch"
  and "Continue", and the question behind its next "Continue". Off by default:
  Axcess then blocks nothing a button sends, except signing out, so a press can
  start, change, or delete things. It goes through what opened in the same tab, embedded parts
  such as a graph tool included, if the scan covers its site. A page that opens in a new tab by a sent form,
  such as a course's eBook, is added to the scan if the scan covers its site,
  and is not opened otherwise. Buttons named Submit, Save, Delete, or Pay are
  still never pressed, nor are "Check my work", "Turn in", "Finish", "Hint",
  "Renew", "Free trial", "Chat", and language menus, nor "Send", "Save",
  "Delete" and "Pay" in Spanish, French, and German. A name counts whether it
  is shown, read out, or part of a picture. In the sign-in form too, and in `axcess scan start` as
  `--let-buttons-send`.
- A scan never signs you out, whichever page, link or button asks for it. It
  blocks more sign-out addresses than before, such as `/users/sign_out`,
  `/Account/LogOff` and `?action=logout`, also when a link or an answer sends the
  browser on to one. It does not press "Log off", "Sign me out", "End session",
  "Switch account" or "Exit" either. A site that signs you out without saying so
  in the button or the request can still do it.
- New scan: under **Check the documents the pages link to**, choose how many
  documents the scan downloads with **Maximum documents to download** (200
  unless changed, up to 20,000), or turn on **Download every document it
  finds** for no limit. Both are in the sign-in form too, and in
  `axcess scan start` as `--max-documents` and `--every-document`. **What
  this scan will do** says which. A document past the limit is still listed,
  and its reason now says how to check it next time. A scan also lists every
  document it finds: it stopped at 2,000 before.
- New scan: **Scanning browser window** replaces the "Show the scanning
  browser window" switch with three choices: **Hidden** (the default, as
  before), **Shown**, and **Open but minimized**, a real browser window kept
  minimized for the whole scan. In a sign-in scan it keeps scanning in the
  window you signed in to, without copying your sign-in to a hidden
  browser. On the command line and for AI agents it is `minimize_browser`.
- A public scan with a browser window (Shown, or Open but minimized) opens
  one window, with a tab for each of its Pages at once, as a sign-in scan
  does. Shown opened a window for every page before. The pages share cookies
  and stored data, so what is chosen on one page can change the next; in a
  Hidden scan each page still starts fresh.
- A scan with a browser window waits for you at a **bot check**, such as
  Cloudflare's, instead of saving the page as blocked and going on. The
  window comes up with that page, and the scan goes on by itself once you
  pass the check. **Skip bot checks** on the scan's page, or
  `axcess scan skip-bot-checks`, goes on without passing it.
- New scan: **Check that forms describe their errors** (WCAG 3.3.1 Error
  Identification), on by default for public websites and off in sign-in scans
  unless you turn it on. It presses
  each form's submit button once, with nothing typed, stops the form from
  being sent, and reports a form that marks fields in error without saying
  in words what is wrong, or shows a general error that names no field.
  A third answer, **Check forms, and send empty ones to this site**, lets
  it send a form whose every field is empty and check the page the site
  sends back, for forms that only the site's server checks. It is never a
  default and is meant for sites you own or test sites. Results appear in the Issues table as "Form shows
  an error without describing it in text", under Mostly sure, or as "Form
  may show an error without describing it in text", under Not sure, when
  the page did something an expert has yet to decide counts (a "Required"
  hint that only turns red, text only screen readers get, a changed
  placeholder, a picture with alt text). Reports made before this change
  keep every result under Not sure. It never
  presses sign-in, payment, delete or search forms. Each result keeps a
  picture of the form before and after the press, and **What was checked**
  says how many forms it pressed, did not press, and could not judge.
- Reports: each completed scan of an opened site has **Compare with**,
  a short list of the site's other completed reports. Choosing one opens
  Compare reports for the two, without opening a report first.
- **Compare reports** shows two reports side by side, each in its own
  panel. Each panel is the report's Issues page, and works like its own
  browser tab: open an issue, filter or search, and **Go back**, while the
  other panel stays as it is. A **Report** list above each panel, with
  **Show this report**, changes that panel's report. The panels sit side by
  side on a wide screen and one above the other on a narrow one.
- Compare reports, opened from a report's tab, starts with the second panel
  empty: a dashed box that lists the site's other reports to choose from.
  It no longer picks the report before for you. **Close** on the second
  panel empties it again.
- Reports and Issues say which check found what. On Reports, a **Rule
  check** column shows whether each scan ran axe, Alfa or both; on the
  Issues page, a **Check** column names the check behind each kind of
  issue. Their hints say who makes each rule check: axe-core by Deque,
  Alfa by Siteimprove.
- Desktop app: the first time Axcess opens, the loading screen says
  "The first time Axcess opens, this can take a minute or two." under
  "Loading", since that first start sets up the reports database and the
  system checks the new app.
- Linux: Axcess as an AppImage, the whole app in one file, for 64-bit
  Linux from 2022 on (Ubuntu 22.04, Debian 12, Fedora 36 or newer), with
  text recognition built in. On Ubuntu 23.10 and later it opens with the
  browser sandbox off, because Ubuntu blocks it for AppImages. When a new
  version is out, Axcess offers the new file to download.
- Windows, without installing: a zip of Axcess for computers where you
  cannot install programs, or to carry Axcess and its reports on a USB
  drive. Axcess keeps everything in the "Axcess data" folder next to
  Axcess.exe, so moving the folder moves your reports too. When a new
  version is out, Axcess offers the new zip and says how to bring the data
  folder along. Do not keep it on a network drive.
- New scan: **Scan every page it finds**, for public scans. There is no page
  limit; the scan ends when it runs out of pages in scope within the link
  depth. Sign-in scans keep their cap.
- Inspector: a Zoom and layout check issue opens the saved copy the way the
  check saw it: 320 pixels wide for reflow, 640 by 450 for text at 200% zoom,
  or with WCAG's text spacing, with the element highlighted. "Show at full
  width" compares.
- **Issue guidance for every issue.** Every rule a scan can run now has a
  guidance card: all 93 axe rules (81 had none), all 58 Alfa rules a scan can
  select (none had one), the three AI review criteria that had none, and
  every image group (17 had none). The 29 existing cards were improved too.
  Each card says what the rule checks, why it matters and to whom, how to fix
  it (with code where it helps), how to test the fix, and when it is done.
  Each was written from the rule's own documentation (Deque University,
  Siteimprove Alfa, W3C ACT rules and Understanding WCAG) and from Axcess's
  code, then checked again against those sources: the second check changed
  wrong causes, a fix that would not pass its rule, and advice that could
  hide a meaningful image from screen readers. Rescan advice names the
  setting the check needs (Alfa or Both, Level AAA, WCAG version 2.2, the AI
  review, the motion check, the vision model), because a default scan skips
  those and the issue would look fixed. `tests/unit/test_guidance_cards.py`
  fails when a rule has no card, or a card breaks the plain-language rules.
- **Hover hints** on words that need explaining: the Issues table's Type and
  Found by tags (in the glossary's own words), its column headers, the
  priority bands, the level badges, Compare's New, No longer found and Still
  found, and status chips. They follow the Hints setting; a column header's
  hint also shows on keyboard focus and is read as its description. The
  Issues glossary now explains the priority bands too, and an occurrence's
  page says what the chosen status means ("Fixed" is a person's decision;
  Axcess does not check it).

### Changed

- **The website looks like the app.** The public site now has the app's new
  design: a tinted page with a soft light at the top, white cards with a faint
  shadow instead of grey outlines, a header and sidebar with no line under
  them, a flat main button, and quieter second buttons. The dark theme is the
  app's near-black "ink" instead of navy. Page titles are 32 px bold, and
  headings under them are smaller, so the title leads. The home page's
  sections all sit on the page instead of alternating grey and white bands.
  Text keeps 7:1 contrast in both themes, and outlines come back for readers
  who ask their system for more contrast.

- Desktop app: the loading screen is dark when Axcess opens in dark mode.
- Sign-in scan: the card you see while you sign in is shorter. It no longer
  shows the "Sign-in" label, the line that names the site, or the box "What
  happens when you start". It still names the site when Axcess shows a sign-in
  that was already in progress instead of opening a new one.
- A running scan: **Pages and checks** no longer has a paragraph over its table.
- When a page breaks one of the browser checks, such as the keyboard check, the
  page loses only that check, and the log says so. The other checks still run.
- When a scan stops or a page's browser tab crashes in the middle of a page, the
  checks already done on that page are kept. **Continue scan**, or the next try in
  the same scan, runs only the checks that were not done. Before, a tab that
  crashed lost all of the page's checks, and a page that Stop cut off kept the
  checks it had missed. **Continue scan** now counts such pages, as in
  "1 page not fully checked yet". A page that is different by then is checked from
  the start. A check that loses the page's tab twice is left out, and the page's
  other checks go on without it.
- A page where a check failed or ran out of time no longer counts as checked, in
  **What was checked** and in Compare reports. A new report can show a lower
  number than an older one of the same site. The form error check also no longer
  skips a form it had no time for, when another page has the same form.
- The audit report's **Coverage and method** table and the Product roadmap page
  now list the form error check. Both had left it out.
- **What was checked** in the report of a hosted sign-in scan now says that this
  kind of scan does not record which pages the keyboard, zoom and layout, page
  code and form error checks ran on.
- Click-Through now runs more checks on the menus, tabs and dialogs it opens:
  page code, keyboard traps, hidden focus, moving content, narrow screens and
  zoom, and form errors. Before, only the rule check ran there. A scan opens some
  of them a second time for this, so a page with many takes longer. An empty form
  in a dialog is never sent, even when you let a scan send empty forms.
- A report whose address had wildcards, such as `*.mheducation.com`, is
  listed and named by that address everywhere: in Reports, where it is a site
  of its own, in its title and breadcrumb, and in `axcess report list`. Before,
  it was named and listed by the one site it started at, such as
  `mheducation.com`, beside scans of that site alone. Compare reports now
  compares it only with other reports of the same address.
- **Export report** now offers two files, the **LSA audit report (Excel)**
  and the **ITS technical review (Excel)**. Both list only the problems a
  person confirmed. Before you download, the menu says how
  many occurrences that is, and how many are left out.
- Page inspector: **Manual review** asks one question about each flagged
  element, **Is this a real problem?** There is no dialog to open and close.
  **Yes, confirm it**, **Yes, but a repeat of…** and **No, not a problem** each
  save in one press and show the next element to check, also from one page
  state to the next. **Undo answer** takes back the last one. Two counts beside
  the question say how many of the page's flagged elements are **checked** and
  how many are **to check**. When it opens, the saved page scrolls to the
  element it asks about.
- Page inspector: a repeat says which confirmed problem it is the same as,
  because one issue type can hold several. **Yes, but a repeat of…** opens a
  list of the problems confirmed so far, on this page and on others. When the
  page has more elements of the same kind, **If yes, include 9 more like this
  one** answers them too, and says which ones they are. Where a check could not
  decide, that box starts clear. **Change title** gives a problem a name of your
  own. Repeats marked before stay, and say no problem until you choose one.
- Page inspector: the outlines in the saved page say what is left. A dashed red
  one is not checked yet; a solid green one with a check mark is. While Manual
  review is open, yellow rings show what goes with the element you are on. Press
  an outline, or Enter on it, to review that element. The **?** beside **Hide
  highlights** shows a picture of each.
- **LSA audit report**: each confirmed problem has its title and its own number
  of repeats, such as “Partners”, 10 repeats. The **AI agent data** sheet has
  both, as `reviewer_title` and `occurrence_repeats`.
- `axcess page review` takes `--repeat-of` and `--title`, and `axcess issue
  show` lists an issue type's confirmed problems with their numbers.
- **No, not a problem** and the status **Not a problem** are one decision:
  each sets the other. The Excel files do not mention such an occurrence, not
  even in a count. Occurrences that already have this status get the answer
  when you update.
- Page inspector: issue notes save by themselves. The notes Axcess suggests
  are now a few short lines in plain words: what is wrong, where it is, what
  the check measured, and what to click to see it.
- Page inspector: when issue notes could not be saved, the **Manual review**
  button says **Not saved yet**, and leaving the page asks first. A link or
  Back opens **Leave without saving your notes?**, with **Stay on this page**
  and **Leave without saving**; a reload or a closed window gets the same
  question from the browser or the desktop app. Until now they were lost
  without a word.
- The **LSA audit report** replaces **Issue types with fixes (Excel)**. It
  is the audit report form of the University of Michigan College of
  Literature, Science, and the Arts (LSA), filled in: a cover sheet, a
  summary, one row for each issue type with its category, WCAG criterion,
  severity and fix, and a sheet for an AI agent. An issue type with more
  than three confirmed problems, or with pictures to show, gets a sheet of
  its own. It shows each image with a confirmed problem, when the scan saved
  it, with a link to the original and the alt text the local AI model
  suggested, when there is one. A redacted copy has no pictures. For a
  problem with no WCAG criterion, it names the best practice and links W3C's
  page about ARIA (its rules for names and roles in page code) or another page
  about it. Its **Reference** sheet lists every best practice with its links.
- The written report, the fix brief for a coding agent, the **Occurrence
  list (CSV)** and **All report data (JSON)** left the **Export report**
  menu, because they also hold results nobody has checked. You can still
  get them: see "Other files, for scripts and other tools" in the report
  guide.
- A problem that shows only after two clicks or more: the LSA audit report,
  Jira tickets, the written report, the CSV, the JSON and the `axcess` command
  now name every control to click, in order. They named only the last one,
  which is not on the page when it loads. When the scan saved only the last
  one, they still do.
- Jira tickets now say how sure Axcess is, in the words of the Issues table
  (Mostly sure, Measured, Not sure or For information), and how to fix the
  problem, in a few short steps. They used to call every result that is not
  from axe or Alfa "Not sure", even one that Issues calls Mostly sure, and a
  result that axe could not decide a failure. The CSV has both in two new
  last columns, `how_sure` and `how_to_fix`, and the JSON in two new fields,
  `review_lane` and `how_to_fix`.
- The Jira ticket for an image on hundreds of pages was longer than Jira takes.
  It now lists the pages that fit, and says how many more there are.
- The CSV, the JSON, Jira tickets and the Markdown inventory now judge the alt
  text of a drawing in the page code (SVG) as the Issues page does. They called
  it adequate, whatever it said.
- A new look for the whole app. Cards float on a softly tinted page with wide,
  faint shadows instead of grey outlines. Page titles are larger and bolder,
  and report numbers are bolder. Buttons have a quiet fill and no outline, and
  only text fields keep one. In the dark theme, the background is a near-black
  ink in place of navy, cards are clearly lighter than the page, main buttons
  other than New scan are maize, and light blue marks only what you can press
  and the place you are in, so a report's numbers no longer look like links.
  The sidebar and the top bar stand above the page on a soft shadow, with no
  line. Every text colour still has at least 7:1 contrast. The lines between
  table columns stay. **Contrast** in Settings (**More** and **Most**) and
  Windows High Contrast bring the outlines back.
- The report's tabs no longer have a line and a pointer under them.
- A switch with a few choices, as in Settings, shows a tick on the chosen one.
- New scan: **Open menus, tabs, and pop-up windows (Click-Through)** is under
  **Pages to scan**, above the site search, no longer under **Checks**. It finds
  what is behind a page's controls, and adds the pages they lead to. **What this
  scan will do** lists it under **Pages to scan** too. Scans work as before.
- New scan: **Checks** is in three parts, each with a heading and an icon:
  **Standard** (the level, the WCAG version and the rule check tool),
  **Checks on each web page**, and **Documents** (the document check and its
  settings). The forms question is now last in its part.
- Every scroll bar in the app, the page's own included, looks like the one
  over a wide table: a thin steel-blue bar that is always shown and turns
  navy under the pointer (light blue in dark). The grey bars with arrow
  buttons are gone. The bar has at least 3:1 contrast on every background
  it sits on.
- Images tab: **Text in the image** and **Current alt text**, the two the
  verdict compares, are the same width and the widest columns. The alt text
  had what the other columns left, sometimes one word to a line. An image's
  file name wraps after a hyphen, as on the Documents tab, not in the middle
  of a word.

- Scans without a window now run the full Chromium, the same browser as a
  visible window, instead of Playwright's stripped-down headless build,
  which sites can tell apart. This covers public scans, sign-in scans after
  you sign in, and the Google Drive download. It uses a little more memory
  and starts a little more slowly.
- New scan: **Follow links to subdomains** stays under the address you start from.
  A scan of www.bus.umich.edu follows links to bus.umich.edu and the sites under
  it. It used to go on to lsa.umich.edu and the rest of umich.edu. So a new report
  can have fewer pages than an older one. An older report that you continue keeps
  the old rule.
- New scan: **Fast scan** works with Rule check (axe) too. Neither rule check, axe
  or Alfa, checks a page that was read without a browser, and the report says so.
  Alfa used to open such a page in a browser of its own.
- The commands `audit crawl`, `audit export`, `audit status` and
  `audit synthesize` are gone. Use `axcess scan start`, `axcess report export`,
  `axcess scan status` and `axcess report list`.
- Scans check a page faster: 9 seconds instead of 11, in a test with 27 saved
  pages of 11 websites. Occurrences that show together, such as the links of a
  menu, are now cut out of one screenshot instead of one each. In the report,
  each still has a screenshot of its own. For an element taller than the
  window, it now shows where the element begins, unless the scan has just
  clicked something: then it shows the part in view. A page with a stuck
  frame (an iframe whose script never ends) no longer holds up the scan 30
  seconds for each screenshot.
- Page inspector: Issue guidance, Scan evidence, AI analysis assistant,
  Manual review and Element information are a row of buttons, each opening
  its drawer under the row, one at a time, instead of a stack of closed
  sections. The drawer left open is open again on the next page inspected.
  A closed drawer keeps what was typed in it.
- Page inspector: Scan evidence names the issue type once, then lists its
  occurrences as "Occurrence 1 of 4", "Occurrence 2 of 4", each with its
  code, in a numbered list. It lists three at first; **Show all 9
  occurrences** lists the rest, where "+ 6 more occurrences in this page
  state" used to lead nowhere.
- Page inspector: the header lists the page title, the page URL, then the
  issue type. The title is a step larger than the two lines under it, and
  none of the three is bold. The notes about the view (where the highlight
  is, why one is missing, the window the zoom and layout check used) are in
  the View bar, under Page view and HTML view.
- Page inspector: the **Page state** list is on the same line as Page view
  and HTML view, after them, and short: it names only the last click, such
  as After “Expand to full screen”. The open list says, under each choice,
  how many occurrences it holds and every click to it. The line "A copy the scan
  saved. It can look different from the live page." is gone; the "?" beside
  Page view and HTML view still says so. The buttons under the bar (**Issue
  guidance**, **Scan evidence** and the rest) are white buttons with a soft
  shadow, like **Search** in the sidebar, standing apart with no box around
  them, and the open one is navy. In HTML
  view, **Previous element**, **Next element** and **Copy page code** are in
  the bar too, in the same place as Page view's, not above the code.
- Page inspector: Page view and HTML view are on the same flagged element.
  HTML view opens on the element Page view is on, and its **Previous
  element** and **Next element** move Page view too, so both say the same
  number. The buttons under the bar (**Issue guidance** and the rest) are in
  HTML view too, so **Manual review** and **Element information** are about
  the element the code shows, and each has an icon before its words. Notes you
  typed are kept when you change view. The lines "Page code (DOM), as
  the browser built it" and "2 flagged elements are marked in the code below."
  are gone; the count is in **Flagged element 1 of 2**. A note still shows
  when no flagged element was found in the code, or the code was cut short.
- Page inspector: **Previous element** and **Next element** go through every
  flagged element on the page, in all its page states. From the last one in
  a page state, **Next element** opens the next page state on its first
  element, and the **Page state** list shows it; **Previous element** comes
  back to the last one. The count is the page's ("Flagged element 3 of 4"),
  the number on the highlight matches it, and a screen reader also hears the
  page state. HTML view steps the same way. "N more occurrences are in
  another page state" now names only what the buttons cannot reach.
- Page inspector: on a page with one flagged element, **Show element** is
  now **Scroll to element**, which is what it does. It scrolls back to the
  element and keeps focus on the button; Tab into the copy moves focus onto
  the element.
- Page inspector: HTML view's line ("Page code (DOM), as the browser built
  it", how many elements are marked, whether the code was cut short) is in
  the View bar too, where Page view's notes are.
- The breadcrumb names the site, then the report: "Reports ›
  rooms.si.umich.edu/rooms › Report #44 › …". The site is a link of its own: it
  opens Reports with that site's reports listed.
- Every table has thin lines between its columns, as the Reports table
  does, so a value can be followed up to its column's header.
- Page inspector: "N more occurrences appear only after clicking a
  control…" is said once, under the **Page state** list, not a second time
  beside the page.
- New scan: the page limits (**Scan every page it finds**, **Maximum
  pages**, **Maximum link depth**) are under **Pages to scan**, and **Rule
  check tool** is under **Checks**. The **Limits and rule check tool**
  group is gone, so New scan has four groups.
- New scan: **AI checks on this computer** is now called **Local AI
  checks**. Its description still says the AI runs on this computer only.
- Issues: **How sure**, **Priority**, **Issue occurrences** and
  **Affected pages** are the second to fifth columns, right after the
  issue type's name. **Affected pages** was **Pages**, and is now a plain
  number: its link opened the same list of pages as the issue type's name.
- A row of the Issues table is now an **issue type** (it was a "kind of
  issue"), and the count of places is labelled **Issue occurrences**,
  everywhere you see or hear them. Every screen that shows both counts puts
  issue types first: the Issues summary reads "7 Issue types, 22 Issue
  occurrences, 122 Pages visited", and Reports has the columns **Issue
  types**, **Issue occurrences**, **Pages**. In the Issues table,
  **Issue occurrences** now comes right after **Priority**, before
  **Pages**, and the **WCAG** column is called **WCAG criterion**. The
  Jira export's "Issue Type" field is unchanged: it is Jira's own field.
- Issues: the line "Recommended order: Mostly sure, then Not sure, then
  For information." over the table is gone; the **How sure** column shows
  that order. A screen reader still hears the order. Sorting by a column
  or filtering brings back a line with **Back to recommended order** or
  the count of what the filter left.
- Reports: the "11 sites · 27 scans" line and the **Last scanned** card
  are gone; the first row of the table is the latest site, with **Open
  latest scan**. A scan that is running still shows its progress above the
  table.
- Issues: the line "Based on the report generated…" and **Scan again** are
  gone from the top of the page; **Export report** stays at the top right.
  **Scan again** is still on Reports, in each site's row, and **Scanned**
  there says when each scan ran.
- The comparison table (new, still found and no longer found kinds of
  issues, and the trend) is now its own page, **What changed**, at
  `/scans/<id>/compare/changes`. Compare reports links to it with **See
  what changed between these reports**. Old "Verify changes" (`/diff`)
  links open What changed. The desktop app now lets Axcess show its own
  pages in a frame, for Compare reports; other websites still cannot frame
  it.
- **What changed** opens sooner on a site with large reports: for a report of
  1,937 pages, in 2 seconds instead of 4.5, and in 1 second when you come back to
  it. **Reports** opens sooner after Axcess starts. Axcess now counts a report's
  issues once, and again only when the report changes. If a later scan reads an
  image differently, an earlier report with that image now shows the new count on
  **Reports**, as its issue list did.
- Each place a problem appears is called an **occurrence** again, not an
  issue, everywhere you see or hear it: "Occurrences found" over the
  Issues table, the **Occurrences** column on Reports and in the Issues
  table, the **Occurrence list (CSV)** export, and the counts on the other
  screens. A row of the Issues table stays a **kind of issue**, so a report
  reads "7 kinds of issues, 22 occurrences". People who use Siteimprove
  know these words from it. The Occurrences column's hint and the glossary
  say what an occurrence is: one place a problem appears.
- Reports: opening a site lists its scans as rows of the same table,
  lined up under the site's columns, in a box indented under the site's
  name, instead of in a second table with its own headers. Thin lines part
  the columns. A scan shows its status only when it did not complete
  ("Stopped", "Failed", "Scanning"). The date column is now **Scanned**,
  and the sentence over the table is gone.
- Issues page: the table now comes straight after the numbers. **What was
  checked** (with how many checks ran) and what the labels mean moved
  under the table, and the lines under "Occurrences found" and "Kinds of
  issues" are gone; what the two numbers count is now explained in what
  the labels mean.
- Reports: a scan's **Report #** link is now the one way into its report;
  the **All issues** link beside it, which opened the same page, is gone.
- Reports remembers which sites you opened, and the order, until you
  close the tab: going to another page and back through **Reports** in
  the menu no longer closes them.

- **The numbers over the Issues table lead with what was found.** There are
  three now: Kinds of issue found, Places issues appear (occurrences), and
  Pages visited. Page states opened by clicking is a line under the pages,
  not a number of its own. "Pages checked" is now "Pages visited", because
  the count includes pages that could not be loaded. When some pages failed,
  a line under it says "3 pages could not be loaded", not "3 errors while
  scanning", which read as accessibility errors; when none failed, it says
  nothing.
- **Sign-in scans start when you start them.** "Open browser to sign in"
  no longer creates a scan. Until you select "I'm signed in, start scan",
  New scan shows a "Sign-in" card, not "Sign-in scan #N", and Reports
  shows nothing, so an abandoned sign-in no longer leaves a stopped, empty
  report. If another scan is running when you start, Axcess says so and
  keeps your sign-in. Axcess keeps one sign-in at a time, and a waiting
  sign-in does not stop you running a public scan.
- **Closing the sign-in window keeps your sign-in.** Axcess keeps a copy of
  it in memory only, never on disk. You can still start the scan, or select
  "Reopen sign-in window" to open it again on the page you were on. Some
  sites tie a sign-in to the exact window, so they may ask you to sign in
  again. After 30 minutes with the window closed, Axcess forgets the
  sign-in and says so, with your settings still filled in. Quitting Axcess
  ends it at once.
- **"Cancel sign-in"** next to "I'm signed in, start scan" closes the
  window, forgets the sign-in, and takes you back to the form with your
  entries kept.
- **New scan returns to a waiting sign-in.** The New scan link shows the
  card for your sign-in in progress instead of an empty form. The "Public website" tab is still one click away.

- Versions: 0.2.0 starts a release line the team chooses, and each release
  counts up the last part (0.2.1, 0.2.2 ...). The previews 0.60 to 0.63
  numbered each merge instead and would have reached 1.00 by themselves.
  A copy of one of those is not offered 0.2.x: install it once from the Get
  started page.
- New scan button: it no longer turns grey on the New scan page. It looks
  the same everywhere, and there a screen reader says it is the current
  page.
- Download files are named in plain words, for who each is for and what
  it is, not processor codes: Axcess-0.61-Mac-Apple-Silicon.dmg,
  Axcess-0.61-Windows-Installer.exe, Axcess-0.61-Windows-Portable.zip and
  Axcess-0.61-Linux.AppImage (they were -arm64.dmg, -Setup.exe,
  -Windows-x64-portable.zip and -x86_64.AppImage). A Mac with an earlier
  preview installed is not offered this one: download it from the Get
  started page once. Releases are titled "Axcess 0.61 (preview)", and
  each holds just those four files and the two the Windows updater reads.
- Windows installer: a standard setup wizard replaces the screen that showed
  only an animation. It asks who to install Axcess for (only you, with no
  administrator permission, or everyone on the computer), shows the folder
  and lets you change it, and says where Axcess is installed when it is
  done. Every word in the installer and uninstaller is plain English. Updates still install in
  place from the update dialog. Uninstalling keeps your scans. A copy
  installed by the old installer is not offered updates; uninstall it and
  install the new version.
- Inspector and page code view: stepping through flagged elements uses two
  labelled buttons, Previous and Next (Jump when there is only one), each
  with its own border, beside the count "Flagged element 1 of 3". They were
  two arrows in one box with the count.
- Back returns you to where you were. Open a report from Reports and press
  Back: the table keeps its order, search, page and opened sites, and the
  page is scrolled where you left it. The Reports view is kept in the page
  address, so a copied link opens the same view too. A new page still
  starts at the top.
- A stopped scan's page: with a partial report, "Review what the scan
  found" is now the main button and comes first, with a sentence saying what
  it opens, like the other actions. Every action's button is the same
  width. With no report, "Change settings first" still leads.
- No text in the app is smaller than 14 pixels. Hints, chips, captions and
  table notes were 12 or 13 pixels. Secondary text now stands apart by its
  colour and weight rather than by being smaller. Checked at 320, 390 and
  1280 pixels wide on every main page: nothing is cut off and no page
  scrolls sideways.
- Inspector: the box of page-state links under the Page state picker is now
  one sentence: "3 more occurrences are in 2 other page states. Choose one
  in the Page state list." The links repeated the picker, which already
  lists those page states with their counts. Screen readers hear the
  sentence as the picker's description.
- Issues: the four numbers over the table (Pages checked, Occurrences
  found, Issues found, Page states opened by clicking) sit on the page
  itself, spaced apart, instead of in a white panel cut by lines. The
  table is the one card under the title, and the numbers look like the
  other number readouts in the app. Every colour still has at least 7:1
  contrast. More space above and below the four, and between them, than
  inside each one, so they read as one group without a box.
- Every card and panel has the same rounded corners, like the
  Last scanned card. Several used to look square-cornered because what was
  inside painted square corners over the card's rounded ones: a table's bar
  and last row, the first and last rows of the report's "What was checked"
  box, and the saved copy's bar in the Inspector. The small tables inside
  a section or an expanded site (the checks list, a site's scans) were
  square too: a table's own corners cannot be rounded, so the frame is now
  on the box around it. A site's list of scans now scrolls sideways in its
  own box when it is wide, instead of widening the whole Reports table. The
  New scan settings, sign-in scan panels and summary used 6 pixels, and an
  open section's header had rounded corners where it meets its content.
- Reports: a simpler table, with one header row. The number of scans sits
  under each site's name ("7 scans, 4 completed"), so every column is about
  the latest completed scan, and one sentence over the table says so. That
  replaces the "Most recent completed scan" header over six columns, its
  blue shading, and the Scans column; the table no longer sorts by number
  of scans. Completed comes right after Site. "Open latest scan" is a link
  rather than a button in every row. The order is no longer a line of its
  own, because the sorted column's chip shows it; screen readers still hear
  it when it changes. The search count sits beside the search box. A sort
  arrow stays beside its label's last word instead of on a line of its own.
- Inspector: what the numbered box is on is a short table, with the same
  labels in the same places as you step: what it is, its text or label, its
  size, and its element locator. A long locator shows its end, the element
  itself, on one line; Show all lists one step per line, and Copy element
  locator copies it whole (or, where the browser blocks copying, selects it).
  A Rule check (Alfa) locator is named an XPath, not a CSS selector.

- New scan: every settings group is an accordion row, closed on arrival. A
  failed submit opens the group that holds the field it names.
- New scan: Start scan and Cancel sit at the foot of the summary beside the
  form, where they stay in view while you scroll the settings, and after
  the form on a narrow screen. They were at the top of the page, which
  scrolled away and came before every field in keyboard order. Enter in
  the address field still starts the scan.

### Fixed

- Large reports open much faster. With a report of 20,000 pages, Reports took
  9 seconds to appear and the report itself could run out of memory. Now Reports
  shows its sites at once and says "Counting" until the counts are ready, and the
  report opens in about 2 seconds. The first start after this update can take a
  minute or more, while Axcess prepares your saved reports.
- Issues inside a frame (another page shown within the page, such as an
  embedded tool or video) are now reported on the page that shows it. The
  axe check read only the page itself: a frame's issues were reported only
  when pressing something in it brought them up. Frames from other sites
  count too. A new report can list more issues than an older one of the same
  site for this reason.
- Click-Through presses links that run a script instead of naming a page
  (`href="javascript:void(0)"`). It skipped them, so a scan could miss every
  page behind one, such as a class listed in a course site's menu.
- `axcess sign-in open` says so when you choose to send empty forms but the form
  check is off. It ignored that choice before.
- Compare reports names the setting for sending empty forms in words, not by its
  name in the code.
- **Check narrow screens and zoom** now looks at each page as it opens. Before,
  it could blame the page for a menu or panel that Click-Through had left open.
- The page inspector no longer says **No longer here** about a form field that is
  in the saved page. Taking the scan's pictures changed the field's code a little,
  so the two did not match. Older reports keep this until the site is scanned
  again.
- A scan with its browser window shown no longer opens print dialogs. A page
  that prints itself as it opens stopped the scan until someone closed the
  dialog.
- AI review: a form field that must be filled in is now given to the AI model
  as required, however the page writes it. The most common way was missed.
- A page whose code names an older encoding, such as ISO-8859-1 or Shift_JIS, is
  now read with the right letters. Before, a scan that uses the browser garbled
  accented and non-Latin letters in its title, alt text and links, and could miss
  the pages behind such links. Older reports keep the wrong letters until the
  site is scanned again.
- Fast scan: a page that is not in UTF-8 is now read with the right letters when
  only the server names its encoding, and a page in a Western European language
  also when nothing does. Its links lose no letters. In new reports, the page
  inspector shows the right letters too: it showed wrong ones for every such page.
- Fix suggestions: on a page that still names an older encoding, the text around
  an element now reaches the AI model with the right letters.
- The address of an image is now the one its own page has for it, on every
  screen and in every export. Axcess keeps a file that several sites share
  once, so it used to give the address where a scan first found it, often on
  another site. Older reports get the right addresses the next time Axcess
  starts, from the copy a scan saves of each page. A report whose scan saved
  no copies keeps the addresses it had.
- Page details: a drawing in the page code (SVG) no longer has **Open the
  image**, because it has no file to open.
- Rule check (Alfa): when a scan could not finish a page, many pages after it
  could go without this check. They are checked now.
- Searching a report's images with text now looks only at that report's own
  pages. It also matched the alt text and the address the same file has in
  other reports.
- **Pages visited** sorts a large report by **Issue occurrences** at once. It
  took ten seconds for 2,520 pages. Screenshots also appear faster when Axcess
  keeps many reports.
- Page inspector: a page state whose name is very long opens. Axcess said that
  the report had no saved copy of it.
- Page inspector: closing **Manual review**, or opening another section, right
  after an answer no longer leaves a large empty space above the page.
- Tick boxes with a hint, such as **Remove private details (redact)** in
  **Export report**: a screen reader says the hint once. It was a part of the
  box's name as well.
- **LSA audit report**: an element deep in a page, which the Alfa check can
  record twice, is listed once. The counts in **Export report** have it once
  too, as the ITS technical review did.
- Rule check (axe): a page that loads axe itself is checked with Axcess's own
  copy. Before, Axcess used the page's, which can have fewer rules.
- Scans: a link that nothing can be loaded from, such as one that redirects to an
  email address, is now listed under **Pages visited** as a page that could not
  be loaded. It was counted as three pages and listed nowhere. A document like
  that now says **Broken link**. One such address also no longer costs the scan
  other links, search results or sitemaps.
- New scan: when the site to start at was wrong, **Start scan** works right
  after you correct it. The old message could stop it once more.
- New scan: the motion check said that it finds flashing, which can cause
  seizures. Axcess has never looked for flashing, so check for it yourself,
  also on sites you scanned before. The texts for keyboard focus, documents,
  zoom, images and AI review now say what those checks really find, too.
- New scan: **What this scan will do** lists the reading-order check as not
  included while the vision model is off, because it cannot run without it.
- New scan: when Rule check (Alfa) is not available, the message says what to
  do. In the desktop app, that is to install Axcess again.
- AI features: an image that is too large for Axcess to read, more than 89
  million pixels, is no longer sent to the local AI model. **Suggest alt text**
  says that it is too large.
- AI features: Axcess hides secrets in more parts of a link before the AI model
  reads it, by the same rule as **Remove private details**. It missed a password
  or a token in a link that is part of another link, a session in the path, and
  a secret in a link that starts with "/" or "#" or in a list of image files
  (`srcset`). The same goes for the notes and reasons you save.
- Scans: **AI review** gave the AI model the address of every link and every
  audio file with any secret in it. Now it hides those secrets as well.
- AI features: a link with nothing to hide now reaches the AI model letter for
  letter, up to a "#". An "&" in page code could come out as `&amp%3B`, which is
  another link, and the years in `Plan%202024-2028.pdf` as a phone number.
- Files with **Remove private details** hide a few more secrets in links, such
  as a password with a bracket or an "&" in it.
- AI features and files with **Remove private details** hide one more kind of
  secret in a link: a named code that opens a private file for anyone who has the
  link, such as `sig` (Azure), `X-Amz-Signature` (Amazon), `verifier` (Canvas) or
  `rlkey` (Dropbox). In a redacted file, such a link may no longer open. The log
  file of a sign-in scan hides these codes too. Which links such a scan opens has
  not changed. What Axcess takes out of the notes you save has not changed either,
  so a Dropbox link there still opens. A code in the path of a link, as SharePoint
  and Box have it, can still show.
- Scans: one image with an address that cannot be read, such as
  `http://example.edu:port/logo.png`, no longer costs its page everything else.
  The report showed the page as loaded, with no issues, and without its links
  and documents. Now only that image is left out, and the scan's log says why.
  A form with such an address no longer costs the page its links, nor a
  background image its saved styles.
- Scans: when a page is both in the sitemap and linked from deep in the site, the
  scan now follows its links. It could take them for too deep.
- Scans: a page with thousands of links no longer holds up the whole scan and the
  app window while Axcess reads it. One real page did, for almost three minutes.
- Scans: a link with only a space as its class in the page code (`class=" "`) no
  longer makes the scan give up on the page. None of the page's links were
  followed, so other pages could be missing from the report. The AI review of
  headings now also runs on a page where a heading has such a class.
- Fix brief: its check no longer says that a page passed when the page sent the
  browser somewhere else, such as a sign-in page. It says that the page was not
  checked. It also checks pages whose address has a part like `#/menu`.
- Fix brief: a page that is down, or whose script never ends, no longer changes
  the check's answer for the next pages. The check waits until a page has filled
  itself in, as the scan does. Before, it could pass a page that was still empty,
  or one that had just turned into an error page. Without Playwright or its
  browser, it says what to install. Before, it ended as if the fix had failed.
- **What was checked** says so when what each check found could not load, and a
  search of the issues no longer makes those lines disappear.
- **What was checked**: a page that a sign-in scan could not load no longer
  counts as opened in a browser.
- Desktop app on a Mac: the message about a new version can open the steps for
  the first launch.
- Desktop app: **In progress**, **Fixed**, **Accepted risk** and **Not a
  problem** are saved. They need a reason, and the desktop app could not ask
  for one: the status did not change, and nothing said why. Axcess now asks in
  a dialog of its own, in a browser too. If a save fails or you cancel, what
  you typed is there when you choose the same status again.
- After you change a status, keyboard focus stays on its menu or button. It was
  lost while the status was saved.
- **Keyboard shortcuts: Off** in Settings also turns off the number keys that
  change the status on an image's page. No screen names a key that is off.
- Keyboard shortcuts do nothing while a dialog is open. They acted on the page
  behind it: Ctrl+K opened Search there and left it open.
- Alt+1 to 3 no longer leave the page while you type. On a Mac they type
  characters, such as "#" on a British keyboard. A shortcut held down acts once.
- Public site: when search does not load, a link to all pages takes its place.
- Jira export: an image on about a thousand pages or more no longer makes
  the download fail.
- Excel exports with **Remove private details**: text from a page that
  starts with "=" stays text. Before, a spreadsheet program could run it
  as a formula.
- Excel exports with **Remove private details**: a long button name no longer
  keeps the first half of an email address or a number.
- ITS technical review: a page whose title or address has a character
  Excel cannot hold no longer makes the download fail.
- ITS technical review: it now says how the scan opened the pages: in a Chromium
  browser, in one for some pages only (and how many), or without one. It used to
  say "in a Chromium browser" for every scan, also for a **Fast scan**. The LSA
  audit report now counts the pages in the same way.
- ITS technical review: when a scan checked WCAG 2.1, a problem with 2.4.11
  (a focused control hidden behind something else) now says that WCAG 2.1 does
  not require it. That criterion is new in WCAG 2.2.
- ITS technical review: the sentence about the scan in **Testing tools** is no
  longer a link to axe DevTools, a tool that Axcess does not use.
- Written report: a result of the form error check now shows the right
  place. An image is listed only on its own report's pages, even when
  another report of the same site has the same image.
- The `axcess` command: `axcess report export` now saves every kind of report
  file. It stopped each time with "file: Field required". AI agents that use
  `axcess mcp` could already save them.
- Reports: the table's columns keep their widths from one page of sites to
  the next. They moved by up to 35px when a page had a longer address or a
  different rule check. The table also no longer has a scroll bar of its
  own going up and down.
- A table that scrolls sideways goes as far as you scroll it, and stays at the
  control you reach with Tab. In newer versions of Chrome, the scroll bar above
  the table could pull it back.
- Images and Pages visited have no empty space under their title.
- **View larger image**, **Issue guidance**, **What do these terms mean?** and
  the other buttons that open a dialog open it each time you press them.
  Pressed again right after Escape, the dialog sometimes stayed shut.
- Written report: **Page hotspots** names the pages with the most to fix.
  It counted only the ten places each issue card lists at most, so in a large
  report it left out most of the pages it is meant to show: in three real
  reports, one of its ten pages was among the ten worst. It counts every open
  occurrence now.
- A page that answers with an error, such as 404 or 401, and sends no content
  keeps that status in the report. The full Chromium that scans now use says
  such a page failed to load, so a sign-in scan saved it with no status, and a
  public scan asked the site for it twice.
- Sign-in scans: a page could be in the report as the site's sign-in page,
  with the sign-in form's issues instead of its own. It happened when the
  site signed out part of the scan. Axcess now loads such a page again with
  every copy of the sign-in it holds, before it checks the page. If one copy
  shows the real page, the scan goes on with that copy.
- A scan no longer waits for ever on a page whose style sheets (CSS) load each
  other, or on a style sheet that loads itself.
- A website that keeps sending a page, an image, robots.txt or a sitemap, and
  never ends it, no longer holds the scan for ever. Axcess stops waiting for it
  after 2 minutes.
- One page can no longer hold a scan for ever. A page that crashes, or does not
  answer for 10 minutes, is given up, and the scan goes on with the next one.
  A page that crashed is tried again in a new tab, except in a sign-in scan.
  When only a part from another site (an iframe) is stuck, the page around it
  is still checked. **Stop scan** works at once while Axcess waits for such a
  page.
- Sign-in scans: after a page that crashed or stopped answering, the report
  could say that other pages could not be loaded, though nothing was wrong with
  them. Axcess now scans them. If it cannot open any more signed-in pages, the
  scan ends early, and a note in the report says why.
- On a narrow screen or at 400% zoom, moving through the Reports table with the
  Tab key no longer puts the focus behind the Site column. The table scrolls to
  show the whole button or link (WCAG 2.4.11).
- On a 320-pixel screen, an image's page, **Images, grouped by issue type**,
  **Rule check issues by rule** and Coverage fit without scrolling sideways, and their words are no longer cut
  off or drawn over each other (WCAG 1.4.10).
- With wider text spacing, the links at the top of a report, its tabs, the notes
  about a scan and the Compare reports lists show all their words (WCAG
  1.4.12).
- Page inspector: **Show at full width** looks different when it is on (WCAG
  1.4.1).
- Page inspector: **Copy element locator** now copies in the desktop app, and
  when you open Axcess at another computer's `http://` address. There it only
  showed and selected the locator.
- A link to one occurrence on a page's details now tells a screen reader which
  occurrence it moved to, and a scan's status is read with its name (WCAG
  4.1.2).
- Back, and **Go back** in a panel of Compare reports, return to your place on
  a page you opened by its address too. They could go to the place of another
  page, and such a page could open partway down.
- After Back, keyboard focus is on the link you followed, not at the start of the
  page. Reaching the eighth row of the Issues table again took 26 presses of Tab
  (WCAG 2.4.3).
- Older breadcrumbs, Coverage's occurrence links and the "pages with this image"
  buttons are 44 pixels tall.
- Text fields are easier to see in the light theme: their outlines had less
  than 2:1 contrast and now have at least 3:1 (WCAG 1.4.11).
- On a 320-pixel screen, the fill behind the chosen report tab covered both
  rows of tabs and hid the words "Compare reports".
- The blue line under the column a table is sorted by now shows. A column line
  was drawn over it.
- Table rows have lines between them in the **Most** contrast setting and in
  Windows High Contrast. They were never drawn.
- The chosen report tab and the current page number now show in Windows High
  Contrast.
- When a page of Axcess cannot open, for example right after an update, a message
  stands in its place, with **Reload this page**. The menu stays. Before, the
  whole window turned into an error text for developers.
- Form error check: it now judges forms built from web components, whose
  fields and messages sit inside the component (shadow DOM). Before, such
  forms were not found at all. It also hears the browser's own message for
  those fields, waits for a form a script builds after the page loads, and
  counts a form it could not press (a dialog covering the page) instead of
  leaving it out.
- Form error check: a question that turns red with no words now fails,
  even when the page is built from tables nested several levels deep. On
  W3C's BAD survey, sent empty, the red questions sat too deep in their
  layout tables, so the check saw no error at all.
- **What was checked** also lists the Focus check, the Motion and reading-order
  check, and the Document check, with how many pages or documents each one
  checked. Before, a check that failed on every page looked like one that found
  nothing. In reports you already have, the first two say Not recorded, beside
  what they found. **Compare reports** uses these counts.
- Motion check: a video that plays by itself is no longer reported when it has a
  pause button of its own: one that says pause or stop, that people can see and
  the Tab key can reach, on or beside the video. Before, Axcess recognized only
  the browser's own video controls, so a page that did it right was reported.
- Motion check: when something on the page may pause a video or stop a sound,
  and Axcess cannot tell, the result is now marked Not sure and names it. For
  example, a pause button that works with the mouse, but that the Tab key does
  not reach.
- Motion check: a sound that plays by itself is no longer reported when a volume
  slider is linked to it in the page code (`aria-controls`).
- Motion check: it now finds a video that a script starts. Many sites start
  the video at the top of a page that way, and the page code says nothing about
  it, so the check did not look at one. When only a key press or scrolling by
  Axcess may have started the video, the result is marked Not sure and says so.
- Motion check: a short video that repeats is now reported. Before, every video
  of 5 seconds or less was left out, though one that starts again without end
  moves for as long as the page is open.
- Motion check: a video that nobody can see is no longer reported. A slideshow can
  play the videos of all its slides at the same time, though only one of them
  shows. A closed panel can hold a video that plays, too.
- Motion check: a video at the top of a long page is no longer missed. The
  keyboard check runs first and leaves the page scrolled down, and the browser
  stops a silent video that is out of view. The check now looks from the top.
- Motion check: of two videos on one page, each now has its own element locator.
  Before, both could be called "video", so only one was reported. It also no
  longer misses a video that starts again from the beginning just while Axcess
  measures it.
- Inspector: a form the form error check flagged is now outlined in the
  page copy. For a form with long code, it said the form "may not appear
  here", though the form is on the page from the start.
- Page inspector: a page of a large report opens at once. With 145,258
  occurrences it took five seconds, and the inspector waited again after each
  answer. Issues opens in 1.6 seconds there instead of 2.5.
- **Export** opens sooner on a large report: in 1.8 seconds with 145,258
  occurrences, where it took six. The LSA audit report, the ITS technical
  review, the written report and the fix brief download sooner there too.
- Form error check: it now presses each form as the page loaded it, by
  reloading the page before its first press. The other checks run first on
  the same page. The keyboard and focus checks move focus through every
  field, and a page that checks a field when it loses focus marked it in
  error before the press, so the press changed nothing (Section 508's test
  pages). Click-Through left radio buttons ticked (W3C's BAD survey).
- All scans: a "Back" button on a page led Click-Through off that page. So
  Click-Through missed the rest of the page, and so did the checks after it, such as
  the **Zoom and layout check**. Now the scan stays on the page. The checks after
  Click-Through also missed a page with tabs that change its address. Now they do not.
- Form error check: the scan's log now has one line per form with its
  result, its reason, and, for a form sent empty, the reply's status and
  title.
- **Change status of all** works for more than 500 occurrences or images at once,
  up to 100,000. Before, a larger rule could not be changed there at all. It also
  says how many it is changing. The commands `axcess occurrence set-status-many`
  and `axcess image set-status-many` take as many.
- **Rule check issues by rule** opens faster for a large report. It loads the
  occurrences on screen, not every one: with 145,258 of them, you can use it
  after 0.9 seconds instead of 3.6.
- **Rule check issues by WCAG criterion** lists every occurrence of a criterion, a
  page at a time. The list stopped at 200 and said that was all, even for 36,127.
  Its status filter counts that criterion only, not the whole report. The command
  `axcess issue show` can go past 500 too, with `--offset`.
- About: the desktop app now shows the version you are running, such as
  "Desktop preview 0.2.3". It always said 0.2.0, because the page took the
  number from the web part of the app, which each release does not change.
- Axcess works while the computer has no internet. Reports said "No reports
  yet", and **Save status** did nothing and said nothing until the connection
  was back. When a status cannot be saved, Axcess now says so at once.
- Desktop app: on some networks, the first start ended with "Axcess could not
  start". Axcess looked up the computer's name 53 times to set up the reports
  database. Where each lookup is slow, that took 79 seconds, and the app waits for
  60. It now takes 0.6 seconds.
- **What was checked** no longer says Not selected for **Image text check** when
  only the image model was off. The scan had read the text in the images.
- Issues: a search also finds an issue type by the name of its WCAG criterion,
  such as "contrast".
- Sign-in scans wait 2.5 seconds at most for a page to go quiet, as public scans
  do. They waited up to 10.
- Sign-in scans save what the frames (iframes) of a page hold, as public scans do,
  so the page inspector can show it.
- Stopping a scan: the page now says "Partial report", with "Review what
  the scan found", as soon as you press Stop. It said "No report was
  produced" for about 15 seconds, even when the scan had saved pages,
  because the page count was written only once the scan had wound down.
- Scans: a line of a site's robots.txt that cannot be read, such as
  `Disallow: https://[your-domain]/admin`, no longer ends the scan with no pages.
  Axcess skips that line and follows the others.
- Reports: a site's very first scan now shows while it runs. Starting it
  and going straight back to Reports showed "No reports yet" until the
  page was reloaded.
- The first report you open in a window shows about a quarter of a second sooner,
  with one message while it loads, not two.
- Images, grouped by issue: each thumbnail links to its image's page, and
  a screen reader now reads that link as "Open image #12". It had no name.
- Reports: while a scan runs, its row says how many pages it has so far. It said
  0 until the scan ended.
- Public site, Get started: the yellow note in the download card had grey
  text, below the 7:1 contrast the site keeps for text. It is dark now,
  like the same note everywhere else.
- Issues and Reports: a filter chosen while the search box was still
  catching up with your typing could be lost. Both are kept now.
- Issues: a filter or a search now narrows the table at once. On a report
  with 2,520 pages, the old rows stayed for 2.5 seconds after a filter, and
  for almost 50 seconds after a typed word.
- Tabbing to a long table scrolled the page to the table's middle, away from
  its header row. Now its top comes into view, just under the top bar. A
  table that fits the screen is no longer a tab stop of its own, so Tab goes
  straight to its links.
- Inspector: an element with no box of its own is marked where the reader
  can see it. The numbered box used to jump to the top left of the saved
  copy. Now an element styled `display: contents` is marked around what it
  holds, an option on its list box, and an image map area on the part of its
  image it covers. The table under the toolbar says where the box is.
- A scan that runs while you change statuses, or save an answer in the page
  inspector, keeps every result of the page it is saving. It could lose what a
  click had shown on that page, or the page's documents.
- Hosted Axcess behind a sign-in proxy: a signed request that changes something
  works once, also when two copies of it arrive at the same moment. Both could
  be accepted.
- Hosted Axcess behind a sign-in proxy: scans with the helper app start. They
  stopped before the sign-in window opened, because the helper app refused what
  the server sent it. Use the same version of Axcess for the server and the helper
  app: an older helper app still does not start a scan.
- Hosted Axcess behind a sign-in proxy: a scan no longer opens links that sign out,
  delete or remove something. It did so as the person who had signed in. It also
  leaves out links to documents, such as PDF and Word files. A sign-out link or a
  Word file ended the whole scan. All other scans left these links out already. If
  the sign-in ends on such a page, the scan starts from the website address instead.
- Hosted Axcess behind a sign-in proxy: a page that adds an anchor to its own
  address, such as `#overview` on a page with tabs, no longer ends the whole scan as
  failed. Links with an anchor, such as `help#contact`, are now followed too.
- Hosted Axcess behind a sign-in proxy: a page whose address has a parameter such as
  `state`, `session` or `key`, as in `courses?state=MI`, no longer ends the whole scan
  as failed. If the sign-in ends on such a page, for example one with `?ticket=`, the
  scan now starts there. Before, it asked for a new sign-in every time.
- Sign-in scans, in the app and hosted: a page can now load an address with such a
  parameter by itself, as in any browser. Many sites check that way whether you are
  signed in. Axcess blocked it, so their pages could look signed out. A page that moves
  itself to such an address was reported with the issues of the browser's own error
  page. On a page that does so, the form error check does not run, because it would
  have to open that address again.
- Sign-in scans in the app: a link to an address with such a parameter counts as
  blocked under "How this scan ran". It counted as a page that could not be loaded.
  Axcess does not open these links, because a token in a link can change something.
  Now that includes links with the parameter after a `#`, as in `#/confirm?token=1`.
- Sign-in scans, in the app and hosted: a link with such a parameter inside another
  address, as in `go?next=/confirm?token=1`, now stays closed too.
- Sign-in scans in the app: if the sign-in ended on an address with a ticket, such as
  `home?ticket=...`, the report had no pages, and its settings kept the ticket. The
  scan now starts on that page without the ticket. It also no longer keeps a token that
  a sign-in leaves after a `#`. The log file shows `[redacted]` in place of a ticket or
  a token in an address.
- Sign-in scans in the app: **New scan** says at once that a search page cannot have
  such a parameter in its address, as in `search?state=MI`. Before, you signed in, and
  then that page could not be loaded.
- Hosted Axcess behind a sign-in proxy: when Axcess looks for text in images, it no
  longer opens a page again for each of its images.
- Hosted Axcess behind a sign-in proxy: a page that sends the browser on to another
  website still ends the scan as failed. But no check runs on that website first.
  Before, the keyboard check pressed keys there.
- Hosted Axcess behind a sign-in proxy: one page that is too large, or a missing
  local AI service, no longer ends the whole scan as failed. The scan goes on
  without it. Axcess keeps a note of the reason, now also for a page that crashed
  or stopped answering.
- Hosted Axcess behind a sign-in proxy: a report says what its scan could not
  check, and so do its redacted summary and the helper app's last message. They
  give the number of pages for each reason, such as a page that is too large,
  Alfa that could not run, or no AI help. Before, nothing said that a page was
  missing.
- Hosted Axcess behind a sign-in proxy: a problem with WCAG 1.4.10, 1.4.12 or
  2.4.11 no longer ends the whole scan as failed. For this, update the helper app
  too. The redacted summary now names 1.4.10 to 1.4.13 and 2.4.11 in its list of
  manual checks. It called them "Unavailable".
- Inspector: an occurrence on the whole page (`<html>` or `<body>`, as for
  a missing page language) no longer draws a box around the whole saved
  copy, with its label off the top and the view scrolled to the middle.
  There is no box and no dimming, the view stays put, and the table under
  the toolbar says it is the whole page.
- Inspector: a flagged element taller than the view (a whole `<main>`, a
  long form) is scrolled so its top shows, a little below the edge, with
  the box's number above it. Centring it used to hide both.
- An open report stays on screen when Axcess cannot load it again for a moment,
  for example when the computer wakes up, and so does the Reports page. A short
  message says that Axcess tries again. Before, an error took the place of the
  page, and you lost your place and any issue notes that were not saved yet.
- Inspector: a skip link placed off the screen until it has keyboard focus
  is shown where it appears with focus, and the box is drawn there. The box
  used to be off the screen with it. Axcess reads how the link looks with
  focus from the page's own styles, and never moves your keyboard focus to
  find out. When it cannot read those styles (they come from another
  site), there is no box, and the table under the toolbar says the link is
  off the screen and that pages often show such a link only with keyboard
  focus. Something else off the screen gets no box, and the table says so.
- Axcess in a browser (`make run`, or a server you share): after an update, the new
  version opens. The browser could show the one it had kept, for days.
- Inspector: a flagged link that wraps onto two lines gets a ring on each
  line, with the number on the first. One box used to cover both lines and
  the words beside them.
- Page inspector: **Next element**, pressed while the saved copy was still
  loading its pictures, keeps the element it went to. The box went back to the
  first one, while the count and **Manual review** stayed on the other, so an
  answer could be saved for an element that was not the one shown.
- Inspector: a flagged element that a part of the page cuts off (a
  carousel slide out of view, a menu item that does not fit) is boxed only
  where it shows, and gets no box when none of it shows. The table under
  the toolbar says the part of the page around it hides it. The box used to
  be drawn over the slide or items beside it.
- LSA audit report and ITS technical review: the scan date is the day it was on
  your computer. It was the day in UTC, so a scan that ended in the evening in
  Michigan had the next day's date.
- Inspector: a flagged element inside a closed section (`<details>`) is
  shown: the inspector opens the section in the saved copy and says so. One
  that was not displayed in the saved copy, such as a button in a tab that
  was not open, gets no box, the view stays where it was, and the table
  says it was hidden. The box used to land at the top left, or somewhere
  near the section.
- Guides and public site: the check that forms describe their errors can run in
  a sign-in scan, where it is off unless you turn it on. They said it never
  does. The README's picture and the site also show **Measured**, the fourth
  answer in the **How sure** column.
- Inspector: an occurrence inside a component's own page code (shadow DOM)
  or inside another page shown within this one (an iframe) is no longer
  pinned on a different element that looks the same. The saved copy keeps
  neither, so the inspector counts these and says why they are not
  outlined. A page that draws on a drawing area (canvas) is said to show no
  drawing in the saved copy, which runs no scripts, and a flagged canvas
  says the same.
- A screen you reload, open in a new tab, or open from a saved link shows about
  a quarter of a second sooner.
- On a phone, the Issues page scrolled sideways (to 615 pixels at 320):
  words kept for screen readers in the table were placed against the page,
  outside the table's scrolling box. They now stay inside it.
- Written report (`axcess report export`, Markdown): it shows whole in every
  viewer. Its coverage table named an element as a bare `<title>`, and a viewer
  that passes HTML through hid everything after it, the issues too. An
  element's name in a page's or a rule's text is now shown as text, here and
  in the evidence inventory.
- The breadcrumb's focus ring showed only its sides: the trail clips so a
  shortened name cannot spill, and it cut the ring off at the top and
  bottom. The whole ring now shows around the focused link.
- AI features: after **Yes, remove AI features**, keyboard focus always goes to the
  choice of AI models. Now and then it was lost, and Tab began at the top again.
- An issue's page: the Pages with this issue table was inset from the page
  edges. It now spans the same width as the Issues table, lined up with
  the title.
- Page inspector: a saved page keeps its look when a style sheet on another
  server is redirected, or imports an address that cannot be read. Before, the
  whole style sheet could be missing from it.
- Inspector: on an app-style page that scrolls a panel of its own (a
  sidebar, a dialog) rather than the whole page, the flagged element is
  scrolled into view in that panel, and the numbered box stays on it as the
  panel scrolls. The box used to be left behind at the top or bottom of the
  panel, over some other control. It is hidden while the element is
  scrolled out of its panel.
- **Saved-copy highlights are exact.** An occurrence is outlined only when
  its locator, checked against its recorded markup, or the markup alone
  names one element. Checked against every occurrence in the local reports
  (23,750): the old matcher guessed among identical-looking elements 45
  times and outlined a different element than the only real match 4 times;
  both are gone, and an occurrence that cannot be pinned is said, not
  outlined. Alfa's records are now checked by tag, attributes and text
  (3,653 located, where they were accepted unchecked).
- The current flagged element gets a numbered box with a yellow ring and the
  rest of the page dimmed, at least 18 pixels even for a tiny or empty
  element, and a line under the toolbar says what it is (kind, text, size)
  and its locator. Other flagged elements have a thin dashed outline and no
  tint, so nested ones stay readable.
- Two elements with identical markup but different locators were treated as
  one occurrence, so the second was never outlined; and an occurrence in a
  clicked state was dropped when the same markup was flagged at page load.
- Issue guidance showed the "Why it was flagged" line twice when an issue
  had no card, and that line read "Deterministic axe-core rule failure;
  verify after remediation." The evidence lines are plain now, an Alfa
  issue's title says "a person must decide" rather than "expert decision
  needed", and an Alfa issue keeps its outcome note (a "can't tell" is not a
  failure) after its card's words. The exports print the cards' code as code
  (Markdown) or plain text (Excel) instead of raw tags, and find the same
  card as the issue page, so Alfa and browser-check issues get theirs.
- The Barrier meaning said a new scan "confirms the fix". It now says to
  test the fix, then scan again to see if it is still found: a later scan not
  finding an issue does not prove it was fixed.
- With hints set to Always, focusing a control took its hint away while the
  hint showed, so a screen reader lost the control's description.
- **Needs review issues are highlighted exactly, as Barriers are.** AI review
  issues outlined nothing: the inspector compared their stored rule
  (`semantic:2.4.4`) with `2.4.4`. Each is now outlined by the element the AI
  review read, found by its place in the saved copy, because its `a[ord=6]`
  is not a selector a browser can use: all 1,032 local occurrences, where
  their code alone would have missed 64 (cut at 300 characters) and left 29
  ambiguous. An Alfa "can't tell" issue outlined the same rule's failed
  occurrences too, and the reverse; each outlines only its own now.
- Images with text issues outline their images: each by its place among
  the saved copy's images, checked against its address and alt text (1,867
  of 2,105 local occurrences). The other 237 are backup copies inside
  `<noscript>`, each with an outlined twin; the inspector says it does not
  show them. The evidence list shows each image's alt text and text.
- The focus, keyboard, motion and reading-order, and zoom and layout checks
  keep only the first 240 or 300 characters of an element's code, without
  marking the cut, so a longer element matched nothing even where its
  selector named it. That code now matches as the start of the element's:
  zoom and layout occurrences not found fell from 156 to 20 (those 20 are
  no longer in the saved copy), and every focus occurrence is found.
- **Pages at once (workers)** now also sets how many pages are fetched from
  the site at once. It stayed at 2, so every worker past two waited: on a
  test site 32 workers took 12.3 s against 14.5 s for 8, and now take 5.5 s.
  Page requests per second still paces the site.
- Scans: an image that is on many pages, such as a logo, is downloaded, read
  for text, and reviewed by the local image model once, not again on every
  page. On 200 pages of a real report that is 504 downloads instead of 1,301,
  and 8 reviews by the model instead of 412. The report is the same. The model
  still reviews an image again on a page where its alt text, or the text around
  it, is different.
- New scan: on a narrow screen, the Scan type tabs' highlight covered half of
  the second tab's name. It now fits the selected tab.
- New scan: after Back, the form is as you left it. It was empty, with every
  setting at its default. Axcess keeps it until you reload or close the window.
  It does not keep an address with a password in it, or a browser name you typed.
  After "Scan again", the form no longer stays on "Loading the settings…". It did
  when you chose the other tab, when you cancelled a sign-in that was waiting,
  and, for a report made with a sign-in, when you went Back. Back now returns to
  the page you came from.

## 0.60 - 2026-09-26

### Added

- **Compare reports** replaces Verify changes: New, No longer found and Still
  found issues since an earlier report of the same site, a trend over every
  completed report, and notes on what was checked in each.
- **WCAG version**: scans check against WCAG 2.1 (the default, the current
  U-M standard) or 2.2, in New Scan and as `--wcag-version`.
- **Reports grouped by site**, one row per site with its most recent
  completed scan, and a Last scanned card. The app opens on Reports.
- **Retry with the same settings**: GET `/api/scans/{id}/settings`, "Change
  settings first" and "Scan again with faster settings" for a scan that failed
  or was stopped.
- **Settings** for how the app reads: theme, text size, contrast, colour
  vision, font and spacing, focus indicator, target size, table density, and
  confirmations and shortcuts; a keyboard shortcuts list; and an About page.
- **Export panel** with the formats a report offers (GET
  `/api/scans/{id}/exports`).
- **Issue filter menu**, including "Found by": WCAG, Click-Through and Alt Text.
- **Issue guidance**: an issue's what it is, how to fix or confirm it, and
  why it matters open together in one dialog from the issue page.
- **Previous / Next flagged element** on the inspector's rendered page.
- **Delete report**, in a "Delete this report" section at the end of the Issues page.
- **Settings from Search**: type a setting's name in Search (Cmd/Ctrl+K) and
  its choices are results; Enter applies one and Search stays open.
- **Pages and checks** on a running scan: a row per page and a column per
  check, each cell Done, Checking, Waiting or Not run.
- Reports shows a running scan's progress, with a link to it.
- The inspector says when other page states hold more occurrences of the
  issue, how many, and links to each state.
- The website's "What Axcess checks" page has a short card for each check,
  and each row of a report's "What was checked" table links to its card.
- CI runs the desktop release's version pick, stamp and installer-name check
  on every pull request, and builds both installers on pull requests that
  change the desktop app or its release workflow.
- This changelog.

### Changed

- Occurrence screenshots **outline the flagged element** instead of drawing a
  circle over it. Reports made before 0.60 keep their circles until the site
  is scanned again.
- Every table uses one shared module: a top bar with search, one Filter
  menu and the pager. Column headings are centred, with short values
  centred under them and running text left-aligned.
- The Issues page says only when its evidence was captured ("Based on the
  report generated ..."), shows its four numbers as cells (the number, what it
  counts, one line), and no longer splits the table with a header row per type.
- **What was checked** is a table: status, result, and one line each on what
  the check does and its limit, with the checks that ran first. The check
  names follow the rest of the app ("Rule check (axe)", "AI review").
- **Scan in progress** wears the report header and leads with one progress
  bar, the three steps, the time left and Stop scan. Each check's totals and
  live updates are behind Show details.
- Compare scans is now **Compare reports**.
- Table cells have more room: wider padding and taller rows. The Table
  spacing setting's Tight and Roomy each step up to match.
- Settings' quick presets sit on one row under their explanation.
- New scan: Reset to default settings moves to the top right of the summary,
  beside "Customized", and shows only once a setting has changed.
- Each check in "What was checked" says what it does and its main limit in
  one sentence each, across the whole column; its card on the website keeps
  the rest.
- The running scan's table drops its check columns when the scan's checks
  are not recorded page by page, and shows a single-page app's pages by
  their route ("/#/about") instead of "/" for every row.
- Long control names in the inspector's Page state list are cut short, and
  the Issues search box's hint fits it ("Issue name or WCAG number (1.4.3)").
- Compare reports reads trend first, then the change cards and table, with the
  coverage notes last.
- The issue pages table drops its Open live page and Stored evidence
  columns; both are one step away on a page's screenshots view.
- The inspector's "Page state" picker says what its counts count ("At page
  load: 19 occurrences").
- Clicking a site's name on Reports expands its scans.
- The project version moves from 0.1.x to two-part versions: this is 0.60,
  and each desktop release from `main` is the next (0.61, 0.62, ... 0.70).
  npm and the Windows installer still get a three-part package version
  (0.61.0); every name and label people see says 0.61.

### Fixed

- The scan settings endpoint no longer returns `user:password@` for a seed
  URL too malformed for `urlsplit` to parse.
- One older report with a start address too malformed to parse no longer
  breaks Reports or every report's link to its previous report.
- The desktop build no longer stops at its version stamp when the version is
  the one package.json already has, as on the first 0.60 build.

### Performance

- The final screenshot pass centres each element with one scroll call:
  about 26 ms per capture, down from 42 ms.
- Reports counts each completed report's issues once, not on every refresh,
  and counts again only when the report's evidence changes.

### Accessibility

- A live status line reads the count of each issue type as filters change.
- The labels glossary has real headings, and each term sits above its
  definition, drawn as the chip the table uses.
- The Issue guidance dialog is a native modal: focus is trapped and returned,
  Escape closes it, and a focused link cannot scroll under its header
  (SC 2.4.11).
- Check status chips pair colour with a check mark or dash and a word; the
  inspector's current flagged element is blue on yellow, the others red.
- In the page code (DOM) view the current flagged element is blue with a
  thicker bar, the others yellow, so the one you moved to stands out.
- Search's results are a listbox of named groups. A setting's current
  choice says "Current setting" beside a tick.
- The Reports site toggle's name includes its visible text (SC 2.5.3).
- Screenshot captions and alt text describe the outline marker.

### Security

- Credentials are stripped from unparseable seed URLs (see Fixed).
- A start address's `user:password@` never shows: not in a label, a tooltip
  or a delete prompt.
- The frontend's build-time dependencies take npm audit's semver-compatible
  patches, from 10 findings to 2.

### Docs

- Merged with main's plain-language rewrite (PR #36): interface words follow
  docs/plain-language.md and lib/terms.ts, and numbered reports read "Report #N".
- Reading your report, the glossary, the developer guide (`--wcag-version`),
  Adding a check, and the release docs and diagram match the app as it is.
