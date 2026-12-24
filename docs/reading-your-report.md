# Reading your Axcess report

A report is one completed scan, or a stopped or failed scan that saved at
least one page: the pages Axcess tested, what each check
found, and the [evidence](glossary.md#evidence) behind each result. Under
**Pages visited**, the report says how many pages the scan found and how it
ended, and **How this scan ran** lists its maximum pages and maximum link
depth. A stopped scan's report covers the pages it visited, the same way a
report with a page limit does, and
[Continue scan](#continue-scan-visit-the-pages-and-check-the-documents-left)
can add the pages and documents it did not get to. This guide
explains every screen, column, and export, and what to do next. Terms link to
the [Axcess glossary](glossary.md). A report is evidence for people to review;
it never proves [WCAG](glossary.md#wcag) conformance or legal compliance.

## On this page

- [The report groups at a glance](#the-report-groups-at-a-glance)
- [Find a problem and fix it (for developers)](#find-a-problem-and-fix-it-for-developers)
- [The report summary](#the-report-summary)
- [The Issues tab](#the-issues-tab)
- [The Documents tab](#the-documents-tab)
- [The full evidence record](#the-full-evidence-record)
- [The note that shows which button revealed a problem](#the-note-that-shows-which-button-revealed-a-problem)
- [Recording decisions](#recording-decisions)
- [Exports](#exports)
- [Compare reports after a fix](#compare-reports-after-a-fix)
- [Acting on findings](#acting-on-findings)
- [Delete a report](#delete-a-report)
- [What the report cannot tell you](#what-the-report-cannot-tell-you)

## The report groups at a glance

![Diagram of the three report groups in the How sure column. Mostly sure holds rule-engine failures from axe-core and Siteimprove Alfa, including problems found after clicking or after a configured search, and clear form errors, where a field is marked in error with no text that says what is wrong; confirm them on the page, fix, and rescan. Not sure holds browser checks, the keyboard trap check, form errors that are unclear, motion checks, text in images whose alt text is missing or does not match, AI checks, and Alfa "cannot tell" results; a person tests and records a decision. For information holds images whose alt text already matches and older records kept for history; no action is needed.](images/diagrams/report-groups.png)

Each [issue type](glossary.md#issue-type) lands in one report group,
based on the check that found it and its result. Only rule-engine failures,
the form error check's clear failures, and the page code check's facts (such as
a field named only by its placeholder text) are marked Mostly sure. Most
browser checks that measure the page with no AI are marked
[Measured](glossary.md#measured); the glossary names the three that are not.
Anything a model or a person has to judge is marked Not sure. The Issues table
opens showing every issue type; a line over the table counts each kind, and
**Show only Mostly sure and Measured** narrows it. (The diagram above predates
Measured.) The app
shows the report group in the Issues table's **How sure** column: how sure
Axcess is that the issue type is a real problem.

| Report group | What to do |
| --- | --- |
| [Mostly sure](glossary.md#mostly-sure) | Start here. Confirm it on the page, fix it, and rescan. |
| [Measured](glossary.md#measured) | A browser check measured it with no AI. Check it on the page before you report it. |
| [Not sure](glossary.md#not-sure) | Test it on the page and record a decision before anyone calls it a problem. |
| [For information](glossary.md#for-information) | Nothing to fix. It shows you what was checked. |

## Find a problem and fix it (for developers)

On the **Issues** tab, select the name of a
[issue type](glossary.md#issue-type) to open
[its page](#the-full-evidence-record). From there:

| You need | Where it is |
| --- | --- |
| The page URL | **Pages with this issue type** lists each page's title and URL. In the inspector, the address after **Page URL**, under the page title, is a link that opens the page on the real site. |
| The element code | In the inspector, **Scan evidence**, a drawer above the page, names the issue type once and lists its first three occurrences, "Occurrence 1 of 4" and on, each with its element code (HTML). **Show all 4 occurrences** under them lists the rest. **Element information**, another drawer there, gives the element locator (CSS selector) of the element you are on, with **Copy element locator**. A page's **Page details**, linked from its screenshots view, lists every occurrence on that page with its **Element code (HTML)**. Apart from the inspector's **Element information**, the app does not show element locators (CSS selectors); the CSV, JSON and Excel exports have them, in `target_selector`. |
| An image with text in it | For an [image of text](glossary.md#image-of-text), the page's **Page details** lists the image under **Images on this page**, with **Open the image** (the image's address), any alt text, and the text read from it. Search your code or content system for that image address. |
| A screenshot | The **Screenshots** column in **Pages with this issue type** links to a screenshot of each occurrence, when the scan took one. An outline marks where the occurrence was found. For the [form error check](glossary.md#form-error-check), it shows the form twice, **Before** and **After** its button was pressed. If the scan let it send empty forms, **After** shows the page the site sent back. For **Focus Visible**, the screenshot is taken with keyboard focus on the element, so you can see whether it shows where focus is; its caption says so. An occurrence found after a click is shown in the page state that click opened. Rule check (Alfa) results in reports made before 23 November 2026 have no screenshots, because Alfa then ran in a separate browser. |
| The page inspector | Select a page title in **Pages with this issue type**. The inspector opens the page in **Page view**: the copy the scan saved (or the live page, if the scan saved no copy), with scripts off, and red outlines mark the flagged elements. The arrow buttons beside the count, such as "Flagged element 2 of 5", step to the previous or next flagged element of the page, in all its page states: from the last one in a page state, the next button opens the next page state. A page with only one flagged element has **Scroll to element** instead, which scrolls back to it after you scroll away. To move keyboard focus onto the element you are on, press Tab into the copy; Escape takes you back. The one you are on has a thicker blue outline on yellow. **HTML view** shows the page code (DOM), with the same buttons. Above the page, a row of buttons opens one drawer at a time: **Issue guidance**, **Scan evidence**, **AI analysis assistant**, **Manual review** and **Element information**. Press the open one again to close it. The drawer you leave open is open again on the next page you inspect. The bar with **Page view** and **HTML view** has the **Page state** list beside them, and holds the notes about the view: what the copy or the page code is, where the highlight is, how many elements are marked, the window the zoom and layout check used. |

**Issue guidance**, at the top right of the page for an issue type, opens
its guidance in one dialog, with every section open: **What it is**, **How to fix
it** with **Done when**, and **Why it matters, and how to test the fix** with
**How to test the fix**. For Not sure, **How to confirm it** comes second,
and the fix is under **How it should work** in **Why it matters, and how to
fix it if it is confirmed**.

**About this rule** sits in **What it is**, beside the confidence, and
appears only when the rule has its own documentation. Start there when the
issue type has no written guidance.

To reproduce a problem that appears only after a click:

1. Open the page's **Page details**, which groups occurrences under headings
   such as After clicking “Menu”. The heading names only the last control
   used.
2. Select the page title in **Pages with this issue type** to open the
   inspector. It opens on the page state where the occurrences appear. The
   **Page state** list offers At page load and each state where they appear.
   An entry such as After “Settings” says under it "2 occurrences. Click
   “Menu”, then “Settings”.", every control in order, and shows the page
   code the scan saved.
3. On the live page, use each control in that order, then find the element by
   its element locator (CSS selector).

### Record your review of an element

**Manual review**, a drawer above the page in the inspector, is the review
form for the element the arrow buttons are on. It is there when the
inspector was opened for one issue (from **Pages with this issue**), in
**Page view**.

1. Step to the element with the arrow buttons.
2. Open **Manual review**. The form shows at once.
3. Under **Checked by a person**, choose **Checked: a problem to report**, or
   **Checked: a repeat of one already reported** if it is the same problem as
   one you already reported. **Not checked yet** takes a choice back.
4. Write **Issue notes** for the vendor: where it is, what is wrong, and what
   to fix. If the element has no saved notes, the box starts with notes
   suggested from the scan, in the order the ITS team writes them: the page
   state (After clicking “Menu”), the element's text and what it is, the
   problem, and any specifics from the check (such as a contrast ratio and
   its colors). Read and edit them before you save. Saved notes are never
   replaced by a suggestion.
5. Select **Save review**. The form says **Saved.** beside the button.

When the rest of the elements are repeats, such as the same menu again,
report the first one, step through the others with the arrow buttons, then
choose **Mark 9 elements not checked yet as repeats** (the number is how
many). Every
flagged element in the page state on screen with no review yet becomes
**Checked: a repeat of one already reported**, in one press. Elements
already checked, and every note, are left as they are. It is offered once
an element of the issue has been reported, since a repeat is a repeat of
one already reported; until then, the form says "Report one element first.
Then you can mark the rest as repeats in one press." **Undo 9 repeats** then takes exactly those back to
**Not checked yet**.

The review covers every occurrence of the issue on that element, in the page
state on screen. A choice or notes you have not saved stay while you stay
on the page, even when you open another drawer or step to another element:
**Not saved yet** shows beside **Save review**, and on the **Manual review**
button. If you leave the page or reload it with a review not saved yet,
Axcess asks first: **Stay on this page** keeps it, **Leave without saving**
discards it. Any report can be reviewed, finished or not, except a
protected report.

### If you have a ticket or a workbook row, not the app

Reports stay where Axcess ran the scan, so you may get only an export.

- **Jira ticket**: **Page** is the page address. **Target selector** and
  **Failing HTML** locate the element, **To reproduce** names any control to
  use first, and **Rule docs**, when present, links to the rule's
  documentation. These tickets have no fix steps, so ask for the
  **Issue guidance** for that issue type from the app, or use the workbook.
  A ticket for an image of text instead lists **Image URL**, **OCR text**, any
  **Suggested fix**, and each page under **Occurrences** (each place the image
  appears).
- **The "Review locally" link** in a ticket opens only where the Axcess app
  that made the export is running, usually the analyst's computer.
- **Workbook issue tab** (the workbook calls an issue type an Issue, and
  each of the first 40 has its own tab): **Where** names the page, **Element** gives the
  element locator (or the image address), and **User action** says what to
  open first. **What to fix** and **How to reproduce** are described under
  [Exports](#exports). The **Page References** sheet links every affected
  page.

For a nested state, **To reproduce** and **User action** name only the last
control, like the note in the app. Ask the analyst for the full chain, which
the inspector's **Page state** list shows.

## The report summary

A finished report opens on **Issues**, with the **Export report** menu at
the top right. **Reports** shows when each scan ran, in its **Scanned**
column. Three numbers above the table count:

| Number | What it counts |
| --- | --- |
| Issue types | Every row the Issues table shows when it opens: all four report groups. |
| Issue occurrences | Every [occurrence](glossary.md#occurrence): one place a problem appears, such as one element on one page. It counts the same rows as Issue types, in all four report groups. It is not a count of confirmed problems: a person still checks each one. |
| Pages visited | Every page the scan recorded, including pages that answered with an error and most pages that failed to load. |

Two lines under **Pages visited** say more about it:

- How many [page states](glossary.md#page-state) the scan opened by clicking
  menus, tabs, dialogs, and other controls, such as "Plus 30 page states
  opened by clicking".
- How many pages could not be loaded, such as "3 pages could not be
  loaded". This line shows only when some pages failed. These are the
  [pages not reached](glossary.md#pages-not-reached), and most of them are
  already counted in **Pages visited**.

Under those lines, **List the pages visited** opens a table of every page the
scan recorded. Pages that could not be loaded come first, then pages that
answered with an error, such as "Page not found (HTTP 404)". Each row shows
how the page loaded and how many occurrences, images and page states the
checks stored for it, the same counts as that page's **Page details**. A page
that could not be loaded reads "Not checked" in those columns, because no
check ran on it. An element that repeats on many pages, such as a menu,
counts on each page in this table, but only once in the Issues table.

### While the scan still runs

A report whose scan is running opens on the scan's progress page. Once a
page is saved, **See the issues found so far** there opens the report. While
the scan runs, every page of the report has a **Scanning** label and the note
"This scan is still running, so these numbers will change." **View
progress** goes back to the progress page. The numbers do not move while you
read. When the scan ends, the page loads the final results once and says so.
An export made before then holds only what was found so far.

### Continue scan: visit the pages and check the documents left

When the scan found pages it did not visit, or documents it did not check,
the last line under **Pages visited** says how many and ends with
**continue scan**, such as "72 pages not visited yet, 45 documents not
checked yet, continue scan." The Documents tab has the same line under
**Could not check**, such as "45 not checked yet, 3 need a Google sign-in,
continue scan." **Continue scan** looks like a link, but it opens a dialog
and goes nowhere else. It adds those pages and documents to this report; it
does not make a new report. The line does not show while the scan runs, or
when nothing is left.

The pages it can visit are the ones [found but not
visited](glossary.md#pages-found-but-not-visited): over the page limit,
beyond the link depth, or not reached before the scan was stopped or ended.
The documents are the ones over the document limit, not checked before the
scan ended, or whose download got no answer in time, and Google files that
need a Google sign-in.

**Continue scan** opens a dialog. It says what is left and lets you change
the limits for this [run](glossary.md#run):

| Choice | What it does |
| --- | --- |
| Visit the pages found but not visited | Visits the pages left, and the pages it finds on the way. Pages that could not be loaded are tried again. |
| Maximum pages to add | How many pages this run adds, not the report's total. It starts at the number of pages waiting, or at the report's page limit when that is higher. **Scan every page it finds** removes the limit. |
| Maximum link depth | Pages deeper than this stay not visited. The dialog says how many pages were found at each depth beyond the report's own, so you can see what a larger number adds. |
| Check the documents not checked yet | Downloads and checks the documents left, and the documents the new pages link to. Shown only when the report checked documents. |
| Sign in to Google for Google files | Off unless you turn it on. A Google window opens before the run, for you to sign in. The run then checks the Google Docs, Slides and Drive files that need a sign-in, in this report and on the new pages. When the run ends, Axcess signs out of Google and deletes that browser's data. The report then counts as made with a sign-in (Settings, "Reports made with a sign-in"). |
| Maximum documents to download | How many documents this run downloads. **Download every document it finds** removes the limit. |

Turn one of the two off to leave that part as it is. With documents off, the
documents left stay as they are, but the documents the new pages link to
are still checked, as they were on the report's other pages. With pages
off, no page is visited. Every other setting stays the report's own: its
checks, WCAG version, scope and browser name. The
report's results so far were found with them, and the new pages are checked
the same way. Pages the site asked scanners to stay out of (robots.txt) stay
blocked.

With **Sign in to Google for Google files** on, **Continue scan** opens the
Google window, and the dialog shows the same Google sign-in steps as New
scan. Sign in, then press **I'm signed in to Google, continue scan**. If you
close the dialog, the Google window stays open; open the dialog again to
return to it.

For a report made with a sign-in to the site, **Continue scan** opens the
sign-in window again, because Axcess never keeps your sign-in. Sign in, then
press **I'm signed in, continue scan**. A report whose start address held a
password asks for it again.
The command is `axcess scan continue`.

Each time Continue scan runs, the report gets a new run. When it has more
than one, **How this scan ran** lists the **Runs** in place of the maximum
pages and link depth: when each started, its limits, how many pages it
added, and how it ended. The numbers above the table count every run.

Below the numbers, two closed rows open more detail. **What was checked**
shows how many checks ran, such as "7 of 9 checks ran". It opens a table with
one row per check, such as Rule check (axe) and Click-Through, and the checks
that ran come first. **Status** is one of Not selected, Waiting, Checking, Ran,
Partly ran, Did not run, or Not recorded, with a check mark for Ran and Partly
ran. **Result** says what the check ran on and what it found. **About this
check** says in one line each what the check does and its limit, and **More
about this check** opens its card on the Axcess website. The **Form error
check** row also counts the forms it pressed, the forms it did not press
(such as sign-in, payment or search forms, or a form a dialog covered), and
the forms it could not judge
because they tried to send themselves. The focus and visual checks have no
row here. The second row, **What "Mostly sure", "Not sure"
and the other labels mean**, explains the words in the **How sure** and **Where it shows**
columns.

The "could not be loaded" line says how many pages failed. **List the pages
visited** shows which ones. The line also counts other failures while Axcess
scanned a page, so its number can differ from the table's. See
[pages not reached](glossary.md#pages-not-reached) for what the report does and
does not list.

## The Issues tab

Each row of the table is one [issue type](glossary.md#issue-type). The
summary counts issue types, then occurrences. The table's columns, in order:

| Column | What it shows |
| --- | --- |
| Issue type | Its name. Select it to open its page. |
| How sure | The report group: Mostly sure, Measured, Not sure, or For information. |
| Priority | High, Medium, or Low (see [priority](glossary.md#priority)); "Does not apply" for rows marked For information. |
| Issue occurrences | How many [occurrences](glossary.md#occurrence) of this issue type the scan found: how many places it appears. |
| Affected pages | How many pages have it. The issue type's page lists them. |
| Where it shows | Where this issue type shows up: At page load, After clicking, or In an image (see [Where it shows](glossary.md#where-it-shows)). One issue type can show both At page load and After clicking. |
| Check | Which check found it, such as Rule check (axe), Rule check (Alfa), Keyboard check, or Image text check. |
| WCAG criterion | The [success criterion](glossary.md#success-criterion) number with its [level](glossary.md#conformance-level) badge, or "Best practice" (see [best practice](glossary.md#best-practice)). |

Search with the **Search issues** box (the name of an issue type, or the number
or name of a WCAG criterion, such as 1.4.3 or contrast). The **Filter** menu narrows the table by **Level** (Level A, AA, AAA,
or Best practice), **How sure** (a report group), and **Where it shows**. When you choose
one **Where it shows** value, a link to its detailed view appears above the table:
**Rule check issues by WCAG criterion**, or **Images** for In an image.

The table opens showing every issue type. With nothing checked under **How
sure**, all four report groups show, and a note over the table counts each
one and says what Not sure and For information mean. When search, **Level**
or **Where it shows** narrows the rows, the note says it shows every issue
type that matches your filters. **Show only Mostly sure and Measured** in the
note narrows the table to those two. The recommended order is Mostly sure,
then Measured, then Not sure, then For information, each by priority. Select a column header to sort by that
column, and **Back to recommended order** to return. As the filters change, a
screen reader hears how many issue types show and how many of them are in
each report group, such as "12 of 40 issue types shown, filtered: Mostly
sure 3, Measured 2, Not sure 5, For information 2".

The name of each issue type opens [its page](#the-full-evidence-record).
**Delete report**, at the end of the Issues page, is described under
[Delete a report](#delete-a-report).

## The Documents tab

**Documents**, the third tab, lists the files the scanned pages link to or
show inside the page: PDF, Word, Excel, PowerPoint, OpenDocument, Rich Text
Format (RTF), and Google Docs, Sheets, Slides and Drive files. Use it to decide
which file to fix first. Axcess checks the PDF, Word (.docx) and PowerPoint
(.pptx) files, and Google Docs and Slides as the Word and PowerPoint files
Google exports; see [Document check](glossary.md#document-check) for what it
checks.

The tab is laid out like the Issues tab. Four numbers above the table count
the documents, then how many are Mostly sure (it has accessibility problems),
Not sure (if it has accessibility problems) and Could not check (for
accessibility problems).
When some of the Could not check documents were left over the document
limit, not checked before the scan ended, or got no answer in time, a line
under that number counts them and **Continue scan** follows it (see
[Continue scan](#continue-scan-visit-the-pages-and-check-the-documents-left)).
Under the table, two closed rows open more detail. **What was checked** shows
"3 types checked" and opens what the list covers, what the Word and
PowerPoint checks look at, what Axcess downloaded and kept, and what the list
can miss (the same facts as below). **What "Mostly
sure", "Not sure" and the other labels mean** explains a document, the
values of the "Accessibility problems?" column, and the order. A report that did not look for documents shows no
numbers, and its empty table says so.

Each row shows:

- **Document**: the file's name, which opens the document's own page (see
  below).
- **Type**: such as "PDF" or "Word, old format (.doc)", with "Has a form to
  fill in" under it for a PDF with form fields. A Google Doc or Slides file
  says "Checked as the Word (.docx) file that Google exports" (or the
  PowerPoint one) under it: the results are about Google's export.
- **Hosted on**: the site the file itself is kept on, such as
  "docs.google.com", and whether that is "This site" or "Another site". Not
  the pages that link to it, which are in "Pages it appears on".
- **Creation date**: the day the file says it was first created, read from
  the file itself (a Word or PowerPoint file's document properties, a PDF's
  document information). It is not the day the file was posted on the site:
  a file copied from an older one keeps the older date, and on one site we
  measured, half the files were created more than a year before they were
  posted. It can also be wrong if the computer that made the file had the
  wrong date. For a Google Doc, Sheet or Slides file it is the day Google's
  File, Details says it was created; a Google file has a date only when the
  scan was signed in to Google (the **Sign in to Google for Google files**
  setting) with an account that can open it. **Not known** means the file
  does not say, Axcess could not open it, or the report was made before
  Axcess version 0.2.12. Sorting by this column puts files with no date last.
- **Accessibility problems?**: how sure Axcess is that the file has
  accessibility problems. The values are the same words as the Issues table's
  How sure column.
  - **Mostly sure**: a machine check found a problem, such as a PDF with no
    tags, or a Word file with an image that has no alt text.
  - **Not sure**: the machine checks found no problem that makes the file
    hard to use with a screen reader. A person must still check the reading
    order, the image descriptions (alt text) and the table headers. Not sure
    never means the file is accessible.
  - **Could not check**: the row says why. "Axcess does not check this file
    type yet" (Excel .xlsx, OpenDocument, RTF) is different from "Axcess
    cannot check" (old .doc, .xls and .ppt files). Google Sheets are not
    checked because Google asks scanners not to download them. A broken link,
    a file that needs a sign-in, a password, a file over 10 MB, or a slow
    download are reasons too.
- **What Axcess found**: each problem the checks found, by a short name, most
  serious first ("Not tagged", "Images without alt text"); for a Not sure
  file, what a person must still check; then, for a Word or PowerPoint file,
  any **Possible problems** (such as "Tables without a header row", "No
  headings" or "Links that do not say where they go"), which a person must
  judge and which never make a file Mostly sure; for a
  file Axcess could not check, why. Why each
  problem matters is on the document's own page. A file with the same contents as
  one earlier in the list (the same PDF at another address) says "Same file
  as …" and shares that file's result.
- **Pages it appears on**: how many pages link to the file or show it inside
  the page. The pages are listed on the document's own page.

The table opens in the recommended order: Mostly sure, then Not sure, then
Could not check. Within each, files that appear on more pages come first, then
files with a form to fill in, then files with more serious problems. There is
no single score.

As on the Issues tab, every column header sorts the table (What Axcess found
sorts by how many problems the checks found), and **Back to recommended
order** above the table undoes it. The **Search documents** box finds a file
by its name or its URL (for example, `annual report` or `docs.google.com`).
**Filter documents** narrows the list by
Accessibility problems?, Type (PDF, Word, Excel and so on) and Hosted on (this
site or another site), with how many documents have each value. To narrow the
list by when files were made, type a **From** day, a **To** day or both
under **Creation date** (Month, Day and Year; the month can be a number or a
name, such as 4 or April) and press **Apply dates**. From alone keeps files
made on or after that day, To alone on or before it, and both keep the files
between them. Both days are included. **Clear dates** removes them. Files whose creation date is Not
known always stay in the list, because Axcess cannot tell how old they are. Your
search and filters are written under the bar, with **Clear filters**, which
clears them all. The numbers above
the table always count the whole report.

A document's own page works like an issue type's page. At the top right,
**Open the file** opens it in a new tab. Under the heading are its facts
(Accessibility problems?, Type, Hosted on, Pages it appears on). **What Axcess
found** is a table of the checks that ran on the file, each with its result
("Problem found", "Possible problem" or "No problem found") and why it
matters. A Word file gets seven (Alt text for images, Language, Table header
rows, Headings, Heading levels, Link text, Document title) and a PowerPoint
file six (Alt text for images, Slide titles, Language, Table header rows,
Link text, Document title). The checks that can make a Word or PowerPoint
file Mostly sure come first; the rest can only find a possible problem. A
Google Doc or Slides deck has no
Document title row: Google's exports never have a title, and its author
cannot set one. Every PDF Axcess opens gets five (Tags, Text a screen reader
can read, Security settings, Document title, Language), and up to seven more
where they apply: Form field names (a file with form fields); Link text, Alt
text for images, Alt text for formulas, Table headings and Table rows (a
tagged file with links, images, formulas or tables); and Text outside the
tags (a tagged file). Table headings finds a cell that sits under one column
on the page but is tagged in another, so a screen reader reads it under the
wrong heading. Table rows finds rows with more or fewer cells than the
others where no cell was seen out of place. A check that did not apply is
not listed, and a PDF checked before 2026-11-18 ran only the first five. "No
problem found" is not a pass: a person must still check the file.
For a file Axcess could not check, it says why instead. Then a table lists
every page the file appears on, one row per page (up to 2,000), with a search
box and sortable columns:

- **Page title**: opens the page inspector with the link to this file
  outlined on the page.
- **Page URL**: the page's address.
- **How it appears**: "Link" with the link's own words, "Shown inside the
  page" for a frame or embedded file, and "Appears only after pressing" a
  named button for a link that shows only after a click. A page that reaches
  the file in more than one way has one line for each.

To check a file, Axcess downloads it once to your computer, checks it, and
keeps only the result, not the file. A file on another site is downloaded
once; that site is not scanned. Nothing is sent to any other service.

Limits: a link that appears only after pressing a button is found only if the
scan pressed that button, and the scan never presses buttons that may
download, buy or delete something. A file whose address has no file extension
is found only on the scanned site. Sign-in scans, and reports made before this
tab existed, do not list documents.

## The full evidence record

The page for an issue type is its full evidence record. It leads with
**Pages with this issue type**: page title (opens the inspector), Page URL,
Issue occurrences, Screenshots, Status, and **Checked by a person**: how
many of the page's occurrences a person has checked in the inspector, as
**Not checked yet**, **2 of 6 checked** or **All checked**. Both kinds of
checked count (a problem to report, and a repeat). Sort by it to bring the
pages not checked yet to the top. Its header names the WCAG criterion and
the report group, in the same words as the Issues table's **How sure**
column.

**Issue guidance**, at the top right, opens a dialog with every section open:

1. **What it is** (**What Axcess found** for an issue type marked For information): the type and
   what it means, the confidence (high, medium, or low), and **About this
   rule**, then "Why it was flagged", a one-line summary of the evidence.
   Then the facts (WCAG level, Priority, Occurrences across its pages, and who it
   affects) and the rule's description.
2. **How to fix it**, with **Done when** (for Not sure, **How to confirm
   it**).
3. **Why it matters, and how to test the fix**, with **How to test the fix**
   (for Not sure, **Why it matters, and how to fix it if it is
   confirmed**, with **How it should work** and **Done when**).

Escape or the close button returns you to the page.

## The note that shows which button revealed a problem

By default, Axcess opens menus, tabs, dialogs, and other controls (the
[Click-Through](glossary.md#click-through) check), then runs axe-core on each
new [page state](glossary.md#page-state). When a problem was first flagged
after a control was used, the report names that control (here, "Menu"). A
problem visible at page load never gets this note.

| Where | What it says |
| --- | --- |
| An issue page's **Issue occurrences** | Under the count, `1 at page load, 7 after clicking`. Shown only when something was found after clicking. |
| A page's **Page details** | Groups `At page load (N occurrences)`, then `After clicking “Menu” (N occurrences)` |
| Page inspector, **Page state** list | `At page load` and `After “Settings”`, each with `N occurrences. Click “Menu”, then “Settings”.` under it in the open list. When every occurrence came after a click, At page load shows `Issue not here`. |
| Workbook, **User action** column | `Open "Menu" on this page.` or `Load the page.` |
| Written report | `Seen after: activating "Menu" on this page.` |
| Jira CSV | `To reproduce: Load the page, then activate "Menu".` or `Load the page.` |
| Occurrence list (CSV) | `revealed_by`, empty for page-load results |
| All report data (JSON) | `a11y_findings[].revealed_by`, `null` for page-load results |

Image text check results and the Markdown evidence inventory never show it.
Results from a [configured search](spa-search-scans.md) name “Configured
search”, and a control with no readable name shows its tag, such as
`<button>`.

## Recording decisions

Every occurrence starts with the [status](glossary.md#status) New. Then use:

- **Reviewing** while you check it.
- **In progress** once you confirm a real barrier and plan a fix.
- **Fixed** when it is fixed.
- **Accepted risk** when your team decides to accept it.
- **Not a problem (false positive)** when it is not a real problem.

The last four need a reason, which the app saves in the occurrence's history
but does not show again.

You cannot change status in the Issues table or on the page for an issue
type. Instead:

1. On the report's **Issues** tab, open the **Filter** menu and choose one
   **Where it shows** value.
2. For page results, select **Rule check issues by WCAG criterion** (use
   **Group by rule** to change a whole rule). For image results, select
   **Images** (use **Group by issue type** to change every image of one
   issue type at once).

Fixed, Accepted risk, and Not a problem results move to the written report's
Appendix A and leave the Jira CSV. In a Not sure issue type, the
occurrences marked In progress become an issue card. Status never changes a result's
report group.

## Exports

The **Export report** menu, at the top right of the Issues tab, offers the
first five formats. The last two need the API (`/api/scans/{id}/export/jira`
or `.../export/markdown`). The command line saves the Jira file with
`axcess report export <id> jira`.

| Format | Best for | Main sheets or columns |
| --- | --- | --- |
| Issue types with fixes (Excel, `.xlsx`) | Assigning and tracking fixes | A summary, an index with one row per issue type, a tab for each issue type, and supporting sheets (listed below the table) |
| ITS technical review (Excel, `.its.xlsx`) | Handing the report to the University of Michigan Information and Technology Services (ITS) Accessibility Team | The team's own Technical Review form, with only the elements checked as a problem to report (described below the table) |
| Written report (Markdown, `.audit.md`) | A narrative report for stakeholders | Sections from an executive summary to the appendices (listed below the table) |
| Occurrence list (CSV, `.csv`) | Filtering in a spreadsheet | One row per occurrence (per page for an image), 25 columns such as `severity`, `status`, `wcag_criterion`, `page_url`, `rule_id`, `target_selector`, `revealed_by`, and `axe_core_version` (the axe-core release behind an axe row, so you can compare it with another tool's report) |
| All report data (JSON, `.json`) | Scripts and other tools | `scan` (with `axe_core_version`), `findings` (image results), and `a11y_findings` (everything else, each with its `rule_id`) |
| Jira CSV (`.jira.csv`) | Importing tickets | Summary, Description, Priority, Issue Type, Labels, Component; one row per occurrence not marked Fixed, Accepted risk, or Not a problem (one row per image for an image of text) |
| Markdown evidence inventory (`.md`) | A raw list of every result | Every result with its status, including Not sure results |

Sheets in the Excel workbook (Issue types with fixes). The workbook uses
its own words: it calls an issue type an Issue, and each occurrence an
Instance.

- Summary
- Issues Overview: ID, Issue, How sure, Severity, Conformance Level,
  Remediation Ownership, Status, Instances, Pages, and Details
- A tab per issue for the first 40 issues: #, Where, User action, Element,
  What to fix, and How to reproduce
- More Issues, which holds the rest when there are more than 40
- Page Hotspots
- Page References
- Click-Through
- Who's Affected
- Coverage & Method
- Test Tracking
- Manual Review Evidence

### ITS technical review

The ITS technical review is the ITS Accessibility Team's own form. Its
sheets, formulas, lists, styles and reference tables are kept as the team
wrote them. The one change is that rows on Findings Issues fill themselves
in (described below the table). It lists only what a person reported: the
elements reviewed in the page inspector as **Checked: a problem to report**
(see [Record your review of an element](#record-your-review-of-an-element)).
Elements not checked yet, and repeats of a problem already reported, are left
out. Axcess fills in:

| Sheet | What Axcess fills in |
| --- | --- |
| Coversheet | Scan date, site name and main web address, and the checks used. If an expert review records a purpose, it goes in Background. Tester(s), Login info and the other prompts are left for a person to answer. |
| Test Plan | Each place a reported element is, one row each: a page, or a page state reached by clicking (such as "Home, after clicking “Menu”"). URL or location gives the clicks, then the web address. The Description column is left empty for you. These rows are the choices in the Test column. The links to the team's two tutorials (how to choose sections, how to choose functions) are in their own cells above the instructions, because an Excel cell can hold only one link. |
| Summary | A short summary of the scan, in the Narrative Summary box. The form's own counts are left as they are. |
| Findings Issues | One row for each reported element. Issue notes are the notes you saved in Axcess, as written; an element saved without notes gets the issue's name. Test is the page or page state it is in. An issue's rows sit together. Category, Criterion, Impact and "Most affects" use the team's own wording. |
| Reference, Reference Impact | Nothing. They stay as the team wrote them. |
| Info links | A sheet Axcess adds at the end: each WCAG criterion's number and its page on the W3C website. The Info column gets its links from here. |
| Criterion lists | A sheet Axcess adds at the end: for each row of Findings Issues, the criteria in that row's Category. The Criterion drop-down list gets its choices from here. |
| Verified choices | A sheet Axcess adds at the end: the three choices for Verified by a11y team. That drop-down list gets its choices from here. The team's form wrote them in one line separated by commas, which split "Not fixed, tested by UM A11y team" into two choices. |

If nothing has been reported yet, Findings Issues is empty and the summary
says how to report elements.

The form has room for 48 rows. If more elements are reported, Axcess still
lists them all, but the rows after row 49 have none of the form's own drop-down lists or
formatting, and the Summary counts leave them out. The summary text says when this happens.
Those rows still fill themselves in.
In Excel, the Summary's percentages show `#NAME?`, because the form uses a
Google Sheets function (`DIVIDE`). They work in Google Sheets.

**Rows that fill themselves in.** On Findings Issues, each row fills itself
in, as in the team's Google Sheet:

- Choose a Category, and the Criterion drop-down list shows only the
  criteria in that category. For example, Navigation and Consistency shows
  2.4.5, 2.4.6, 3.2.3 and 3.2.4.
- Choose a Criterion, and Info, Impact and "Most affects people who
  are/have" fill in. Info is a link to the criterion's page on the W3C
  website.

The team's Google Sheet does this with a script. An Excel file can't keep a
script, so Axcess uses formulas and drop-down lists instead, which are saved
in the file, of a kind both Excel and Google Sheets support. Rows Axcess wrote use them too, so if you change a row's
Criterion, the row updates. Some limits:

- A criterion that the Reference Impact sheet doesn't list, such as the
  criteria new in WCAG 2.2, has no Impact or "Most affects" text to fill
  in. On a row Axcess wrote, that text comes from Axcess instead, and
  doesn't change if you change the Criterion. On a row you add, those
  cells stay empty.
- An issue with no WCAG criterion keeps its link to the rule's page in
  Info.
- In Excel, the Criterion list may end with a few empty lines. They are
  the unused places in that row of Criterion lists.
- If you type over a formula cell, that cell stops filling itself in.
- Verified by a11y team is colored by its choice: gray for not tested,
  red for not fixed, green for fixed. The whole cell is colored, not a
  rounded label as in the team's Google Sheet, because an Excel file can't
  store those labels. In Google Sheets you can turn them back on: Data,
  then Data validation, open the rule, and set Display style to Chip.
- A file preview, such as one in an email, may show these cells empty.
  Open the file in a spreadsheet app to see them.

Severity comes from the kind of problem, using the team's definitions:

| Severity | What it means for people | Examples |
| --- | --- | --- |
| 5 Blocker | Some people cannot use it at all. | Keyboard focus gets stuck. A control the keyboard cannot reach. Sound that plays by itself and drowns out a screen reader. |
| 4 Critical | Some people can reach it but cannot tell what it is or what it means. | A button with no name, so a screen reader says only "button". A button whose visible words are not in its name. Link text such as "Read more" that does not say where the link goes. An image whose words are missing from its alt text. A form error that is not described in words. A page with no main heading (h1), or no page title. A table cell with no header. A page with the wrong language setting. Links that stand out by color alone. |
| 3 Major | People can still see it and use it, but with difficulty. | Text with low contrast. This is the only kind of problem marked Major. |

The full list of problem types and their severity is in
`src/audit/rules/its_severity.yaml`. A best-practice problem, one with no
WCAG criterion, becomes 1 Best practice unless the list places it. Any
other problem type not on the list is left empty, for you to choose:
Axcess does not guess. Some are left empty on purpose: text spacing,
sideways scrolling, a page locked to one orientation, small targets, and
moving content. Anything that changes what a screen reader says is
Critical, including list structure and alt text that only partly matches.
Check each
issue and its severity before you share the form.

Written report sections:

- Executive summary
- Open barrier summary
- Who is affected
- Coverage and method
- WCAG 2.2 A/AA coverage
- Page hotspots
- Remediation worklist by owner
- Issue cards
- Appendix A and B

Notes on the exports:

- **What to fix** exists only in the workbook. It copies the fix steps for
  the issue type (**How to fix it** in the app, or **How it should work**
  for Not sure) onto the row for every occurrence. It is general advice, not
  advice for that one occurrence, and it is blank when the rule has none. **How to
  reproduce** holds the steps to test the fix, not steps to reproduce.
- Each written report issue card is one issue type: an open Mostly sure
  issue type tied to a WCAG criterion, or the occurrences marked In
  progress in a Not sure issue type. Other open results, including other
  Not sure results, go to Appendix B. The written report counts each
  occurrence as a finding. The workbook Summary's "Issues to fix" counts these
  cards, and its "Occurrences to fix" counts the occurrences in them, so both
  can differ from the Issues table.
- The workbook's Issues Overview has a How sure column, like the Issues
  table. The CSV, the JSON, and the Jira CSV have no report group column.
  The Jira CSV also includes Not sure and
  For information results, so check it before you import. Edits to a downloaded
  file never flow back to Axcess.

### Draft labels

Export menu downloads are labeled a [draft](glossary.md#draft-export) until
the report's expert review is complete and every Mostly sure, Measured and
Not sure occurrence has a status other than New or Reviewing. A draft has `_DRAFT` in
its file name and a notice inside, such as a "DRAFT NOTICE" sheet or an
"Axcess export state" CSV column. The app has no screen for completing the
review yet, so for now every download from the **Export report** menu is a
draft. `axcess report export` saves the same file, with the same label.

## Compare reports after a fix

After you publish fixes, scan the same site again with the same checks.
**Compare reports** shows two reports of the same start address side by
side, each in its own panel. There are two ways to open it:

- From a report, choose the **Compare reports** tab. The report opens in the
  first panel. The second panel is empty and lists the site's other
  reports, newest first. Choose one to show it there.
- On **Reports**, open a site and choose **Compare with** on one of its
  scans, then the report to compare it with. Both panels open at once.

- Each panel is that report's Issues page, and works on its own. Open an
  issue, filter, or search in one panel, and the other stays as it is.
- **Go back**, above a panel, steps back in that panel only. The browser's
  Back button undoes a change of report instead.
- To show a different report in a panel, choose it in the panel's
  **Report** list, then choose **Show this report**. A report cannot be in
  both panels.
- **Close**, at the top of the second panel, takes its report out and
  empties the panel again, so you can choose another. The browser's Back
  button brings it back.
- Wide screens show the panels side by side. Narrow screens show them one
  above the other.

**See what changed between these reports** opens **What changed**. It marks
each [issue type](glossary.md#issue-type), not each occurrence, as one of these:

| Change | What it means |
| --- | --- |
| New | Found in this report but not in the earlier one. Check whether it is a new barrier. |
| No longer found | Found in the earlier report but not found again in this one. That is not proof of a fix. Check the page yourself before you mark its occurrences Fixed. |
| Still found | Found in both reports. Its number of occurrences can still go up or down. |

What changed opens with **Trend over time**, which plots every report of
the site. Select a point in the trend, or use **Show as data table**, to open
that scan's issues or compare it with this report. Below it are the three
numbers; each is also a filter for the table under them. The table has one
row for each issue type, and shows its number of occurrences before and after
and the change between them. **What do
these terms mean?**, at the top right, explains each word.

When the checks, settings, or pages scanned differ between the two reports,
the page says so above the numbers: an issue type can look new or no longer
found only because of what was scanned. Read **What was checked in each report**, at
the end of the page, before you trust a result. See
[rescan comparison](glossary.md#rescan-comparison).

## Acting on findings

A long list is normal for a first scan, and nobody clears it in one sitting.
Progress Over Perfection: each barrier you fix helps someone use the site today.

1. **Mostly sure first.** They top the Issues table; confirm each one, then fix
   it, starting with High [priority](glossary.md#priority). Priority starts
   from the impact rating, so a critical problem on a single page is High.
2. **Then Measured.** A browser check measured these with no AI. Check each
   one on the page and record a decision.
3. **Then Not sure.** Check each one on the page and record a decision.
4. **Batch shared fixes.** Axcess groups by check, not by
   [root cause](glossary.md#root-cause), so look for one template or component
   behind an issue type on many pages, and route the fix to whoever owns
   it.
5. **Rescan** and check your work in **Compare reports** and **What changed**.

## Delete a report

**Delete report**, at the end of the Issues page, deletes the report. It asks
you first, unless **Ask before deleting** is off in Settings. It removes the
report and everything the scan saved for it; image files that other reports
also use may stay in storage. You cannot undo this. You cannot delete a
running scan: cancel it first.

## What the report cannot tell you

- **Whether the site conforms.** The written report calls a clean run
  "necessary, not sufficient" for conformance.
- **What only a person can judge.** Many WCAG 2.2 Level A and AA success
  criteria have no automated check at all. See
  [What you still need to test by hand](https://lsa-mis.github.io/axcess/coverage/#by-hand)
  and [manual testing](glossary.md#manual-testing).
- **Pages and states it never reached** (see
  [pages not reached](glossary.md#pages-not-reached)). A check marked Not
  selected did not run. The image row says whether Axcess read the text in
  images (OCR); it does not say whether the vision model was on.
  Click-Through cannot reach hover-only content, gestures,
  operating-system menus, closed shadow DOM, cross-origin embeds, or page
  states with no change to the page code (DOM).
- **What axe-core could not decide.** axe-core marks some results "needs
  review", such as text over a background image. Axcess lists them as Not
  sure issue types ending ", a person must decide". They are not failures, and
  the scan's count of axe failures leaves them out. Scans made before this
  change do not have them.
