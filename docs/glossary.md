# Axcess glossary

Plain-language definitions of the words you will see in Axcess and in its
reports. Every other Axcess page links here instead of defining these terms
again. If a word is missing or unclear, please open an issue on GitHub.

## Report groups

The Issues table's **How sure** column puts every [issue type](#issue-type)
in one of these four groups: how sure Axcess is that it is a real problem.
The table opens showing every group. A line over the table counts each one and
says what [Not sure](#not-sure) and [For information](#for-information) mean;
**Show only Mostly sure and Measured** there, or the **How sure** boxes in the
**Filter issues** menu, narrow the table. Exports always include every group.

### Mostly sure

A result Axcess is close to certain about. It comes from one of two places:

- a [rule engine](#rule-engine) ([axe-core](#axe-core) or
  [Siteimprove Alfa](#siteimprove-alfa)) failed a fixed, machine-testable
  rule, such as an image with no [alt text](#alt-text). These rules give the
  same result every time.
- the [form error check](#form-error-check) saw a clear failure: after the
  press, a field was marked in error, or a general error message appeared,
  and no text named the field and said what was wrong.
- the [page code check](#page-code-check) read a fact from the page code,
  such as a form field whose only name is its placeholder text.

Start here: check that the result applies to that part of the page, fix it,
test the fix, then [rescan](#rescan-comparison) to see if it is still found.

- Good to know: some Mostly sure issues are [best practices](#best-practice),
  not WCAG failures. The Issues table's WCAG column shows Best practice for
  these.
- Why "mostly": a fixed rule or a clear-looking form error can still be wrong
  about a page, so check each one (see
  [Zero false positive goal](#zero-false-positive-goal)).
- Called "Barrier" in earlier versions of Axcess.

### Measured

A result where a [browser check](#browser-check) measured the page itself and
no AI was used: the [keyboard trap](#keyboard-trap) check, the
[reflow](#reflow) check at phone width, the check for a changed Tab order (positive tabindex), and the
[motion check](#motion-check) when it finds no pause button. The measurement
is repeatable, but it can miss how a person uses the page. For example, focus that looks stuck may leave
with a key the check did not press. Check each occurrence on the page before
you report it.

- Shown when the Issues table opens, after Mostly sure.
- In exports and the written report it is handled like [Not sure](#not-sure):
  it stays a lead until a person records a decision.
- Three browser checks are not Measured: text cut off at 200% zoom
  ([resize text](#resize-text)), text cut off with wider
  [text spacing](#text-spacing), and a focused control hidden behind a sticky
  bar ([focus not obscured](#focus-not-obscured)). A check of a real report
  in November 2026 found the zoom and sticky bar checks reporting problems
  that were not on the page. The text spacing check finds cut-off text the
  same way as the zoom check. All three are marked Not sure until they are
  shown to be right on real pages.
- Added in November 2026. Earlier these results were marked Not sure.

### Not sure

A possible problem, found by a check that cannot be sure, that a person must
confirm before you report it. Open the page and check the item
yourself. If it is a real problem, record that in its [status](#status) and fix
it; if not, mark it as a [false positive](#false-positive) with a short note.

- Found by: the reading-order check, the three browser checks that are not
  yet trusted (text cut off at 200% zoom, text cut off with wider text
  spacing, and a focused control hidden behind a sticky bar), the
  [form error check](#form-error-check) when its result is unclear, the
  [motion check](#motion-check) when it cannot tell whether a button pauses
  the video, image text whose [alt text](#alt-text) is missing or does not
  match, a [local AI model](#local-ai-model) (such as for link text, headings,
  or form labels), an [axe-core](#axe-core) "needs review" result, a
  [Siteimprove Alfa](#siteimprove-alfa) "cannot tell" result, or the
  [page code check](#page-code-check)'s guess that text styled like a heading
  should be one.
- Called "Needs review" in earlier versions of Axcess.

### For information

A record kept so you can see what was checked, not a problem to fix. You do not
need to act on it, and it should not be reported as an issue.

- Examples: text in an image whose [alt text](#alt-text) already says the same
  words, a link whose `title` repeats its own text (found by the
  [page code check](#page-code-check)), and results from older checks that
  are no longer considered reliable.
- Called "Informational" in earlier versions of Axcess.

## Issues and findings

### Occurrence

One place a problem appears: one element on one page, or in one
[page state](#page-state). For example, if three links on one page have no
name, that is three occurrences. A report counts these as "476 occurrences",
and the Issues table counts them in its Issue occurrences column.

- Exports use other words too: the CSV, the JSON, and the written report
  call each one a finding. The [LSA audit report](#lsa-audit-report) says
  occurrence, and so does the list of pages for an image in a Jira ticket
  and in the Markdown evidence inventory. The data that scripts read uses
  it too, such as `occurrence_count`.
- From 26 to 28 October 2026 the app called each occurrence an "issue". It
  went back to "occurrence" because people who use Siteimprove know that
  word for each place.

### Issue type

All the [occurrences](#occurrence) one check found for the same reason (for
images, the same kind of image with the same [alt text](#alt-text) problem).
Each issue type is one row in the Issues table, such as "6 issue types". Its name is in the table's Issue type column.

- Exports use other words: the written report calls an issue type an
  Issue, and also says issue type. The [LSA audit report](#lsa-audit-report)
  keeps its form's column name, "Accessibility Issues identified", and
  says issue type everywhere else.

### Issue

A general word for a problem, as in the **Issues** page and table. When the
app counts, it says [issue types](#issue-type) for the rows and
[occurrences](#occurrence) for the places.

- Until October 2026 the app called one row of the Issues table an issue.
  From 26 to 28 October 2026 it called one [occurrence](#occurrence) an
  issue. Exports still call an issue type an Issue.

### Finding

One result a check recorded, with its page, [element](#element), and
[evidence](#evidence). The app calls each one an [occurrence](#occurrence);
exports and developer tools still say finding.

### Where it shows

Where an [issue type](#issue-type) shows up, shown in the Issues table's
Where it shows column and filter.

- At page load: found on the page as it first loads, by a
  [rule engine](#rule-engine) ([axe-core](#axe-core) or
  [Siteimprove Alfa](#siteimprove-alfa)), a [browser check](#browser-check),
  or a [local AI model](#local-ai-model).
- After clicking: found only after [Click-Through](#click-through) clicked
  something that opens more of the page, such as a menu, tab, or pop-up
  window, so it is in a [page state](#page-state) of its own. It shows only
  when at least one of its occurrences needed the click. One issue type can
  show both At page load and After clicking when the same problem appears in
  both places.
- In an image: words inside an image, and whether its [alt text](#alt-text)
  says the same words.
- Called "Found by", with the values WCAG, Click-Through, and Alt Text, in
  earlier versions of Axcess.

### Root cause

The underlying reason a problem repeats, such as one template or shared style
file (stylesheet) used on 40 pages. Axcess groups occurrences into issue types by the check that found them, not by root cause, so look for a shared
source before fixing page by page.

### Evidence

What a check actually recorded: the page, the element, a code snippet, often a
screenshot, the rule, and the method. It stays with the report so anyone can
check a result later.

### Element

One piece of a web page, such as a heading, image, link, button, or form
field.

### Hidden when the page loads

An [element](#element) a person cannot see on the page as it first loads,
for example a link inside a closed menu. The page inspector says it under
"Where the highlight is", and a document's page says it under "How it appears",
such as "All 6 links are hidden when the page loads". Both use one rule, so
they agree. The technical cause follows in brackets for developers:

| Cause | Screen readers |
| --- | --- |
| `display: none`, `visibility: hidden`, a closed section (`<details>`) | Skip it too. |
| Cut off by `overflow: hidden`, placed off the screen, `opacity: 0`, 1 pixel or smaller | Can still read it, and a keyboard can still reach a link. |

Hidden is not a problem by itself: menus and accordions hide links until
someone opens them. The page is judged as it was when it loaded, so a hidden
link can still show after a click.

### Element locator

The text that finds one [element](#element) in the page code. The rule check
(axe) and the browser checks record it as a CSS selector, such as
`main > h2`. The rule check (Alfa) records it as an XPath, a path from the top
of the page, such as `/html[1]/body[1]/main[1]/h2[1]`. The app does not show
it: each occurrence shows its element code (HTML) instead. The CSV, JSON and
Excel exports keep it, for developers.

## Severity and priority

### Impact

How badly a problem affects people: Critical, Serious, Moderate, or Minor (for
local AI checks, this rating shows how confident the model is). Image checks say
major for Serious and info for Minor, and the [written
report](#written-report) shows Siteimprove Alfa results, which have no rating,
as Moderate.

### Priority

A High, Medium, or Low label in the Issues table. It starts from the
[impact](#impact) rating, so a critical problem is High even on one page. More
pages and more occurrences raise it. Not sure lowers it, so a Not sure issue
type is never High: a person must confirm it first.

### Status

Where an [occurrence](#occurrence) stands in review: New, Reviewing, In progress, Fixed,
Accepted risk (a known problem your team chose not to fix for now), or Not a
problem (a [false positive](#false-positive)). The last four need a short
reason. The [LSA audit report](#lsa-audit-report) uses the same words. Not a
problem is also an answer in the page inspector: see
[Checked by a person](#checked-by-a-person).

### Checked by a person

A person's answer to **Is this a real problem?** about one element, under
**Manual review** in the page inspector:

- **Yes, confirm it**: a person looked at it, and it is a real problem. The
  files in the **Export report** menu list only these.
- **Yes, but a repeat of…**: a real problem, but the same as one already
  confirmed, such as the same menu on another page. The person chooses which
  problem it repeats. Axcess suggests elements of the same kind; it does not
  decide.
- **No, not a problem**: a person looked at it, and it is fine. The files do
  not mention it. This is the same decision as the [status](#status) Not a
  problem, so each sets the other.

With no answer, an element is **not checked yet**. Every answer counts as
checked, as in "3 checked" and "16 to check". The **Pages with this issue
type** table counts them for each page: Not checked yet, 2 of 6 checked, or
All checked.

A confirmed problem has a **title**, such as “Grey links in the menu”, so that
several in one issue type can be told apart. It is the element's own words until
a person changes it with **Change title**. Its repeats are named after it: a
repeat of “Grey links in the menu”.

The other statuses are a different decision. For example, In progress means a
fix is planned.

### Issue notes

What a person writes about one element in the page inspector, for the report:
what is wrong, where it is, and what helps to see it. The box is **Issue notes
for the report**. Axcess writes the first version from the scan. The name
matches the Issue notes column of the ITS technical review. Email addresses,
phone numbers and sign-in tokens are removed when the notes are saved.

## WCAG terms

### WCAG

The Web Content Accessibility Guidelines, the international standard for
accessible web content. Axcess checks against WCAG 2.2.

### Success criterion

One testable requirement in WCAG, numbered like 1.4.3 (Contrast Minimum).
WCAG 2.2 has 55 success criteria at Levels A and AA.

### ARIA

Accessible Rich Internet Applications: page code that tells a
[screen reader](#screen-reader) what an element is, what it is called and what
state it is in, such as `role="dialog"` or `aria-label`. The W3C, who also
write WCAG, publish its rules and a guide to using it well. The
[LSA audit report](#lsa-audit-report) links them for a
[best practice](#best-practice).

### Alt text

The written description of an image that [screen readers](#screen-reader) read
aloud, and that appears if the image does not load. WCAG calls it a text
alternative.

### Alt text verdict

On a report's Images tab, one verdict on each image's alt text:

- **Needs alt text**: the image has no alt attribute, or it has empty alt
  text (`alt=""`) but the scan read text in it. Found in the page code.
- **Needs better alt text**: the image has alt text, but it only partly
  matches, or does not match, the text the scan read in the image. For an
  image with no text in it, the local AI model said so when a person asked.
- **Good alt text**: it matches the text in the image, or the local AI model
  said it is good when a person asked.
- **Needs a person to check**: Axcess could not judge the alt text, so a
  person must. This happens when the image has no text to compare and no one
  has asked the local AI model, or when the local AI model said one alt text
  is good but the image has other alt text on other pages. Empty alt text on
  an image with no text means the author marked it decorative; a person
  checks that it adds nothing. (Called "Not checked yet" until November
  2026.)

A person can ask the local AI model about one image, with the button in its
row, or about every image in the report that has no suggested alt text yet,
with "Suggest alt text for all images" above the table. The model is asked
only then, never on its own.

A verdict from the local AI model, and its suggested alt text, is a lead for
a person to confirm. No verdict proves that the site meets WCAG.

### Conformance

A page conforms to WCAG when it meets every success criterion at a chosen
[conformance level](#conformance-level). A scan cannot prove conformance,
because many success criteria need [manual testing](#manual-testing).

### Conformance level

WCAG sorts success criteria into Level A (the minimum), AA (what most policies
require), and AAA (the strictest). Axcess checks Level AA by default, and you
can choose A or AAA when you start a scan.

### Best practice

A result that is good practice but not tied to a WCAG success criterion,
labeled Best practice. When a rule engine finds one, Axcess lists it with
[Mostly sure](#mostly-sure) issues, so fix the WCAG ones first and treat Best
practice items as recommended. The [LSA audit report](#lsa-audit-report) gives
a page to cite for each: [ARIA](#aria)'s if there is one.

## Coverage

### Scan coverage

What a scan actually checked: which pages it tested, which checks ran, and how
many [page states](#page-state) it reached. The report shows this under **What
was checked**, above the Issues table.

### Coverage page

The page at the bottom of the sidebar that answers two questions in two parts.
**What Axcess checks** is built from Axcess's own code and is the same for
every site: for each WCAG criterion, whether Axcess checks it, partly checks
it, gives AI hints, or leaves it to you, plus an estimate from a published
study of how many real problems Axcess finds. **What Axcess found** counts the
[occurrences](#occurrence) in the completed reports on this computer, after
each scan. Neither part shows that a site meets WCAG. Not to be confused with
[scan coverage](#scan-coverage), which is what one scan checked.

### Crawl

How a scan moves through a site: Axcess starts at the address you give,
follows links and buttons to find more pages, and tests each page in the
[scope](#scope). It also reads the site's sitemap (the list of pages a site
publishes for search engines). It looks where the site's robots.txt file says,
and for the usual file names (such as `sitemap.xml` and `sitemaps.xml`) in the
folder you scan, each folder above it, and the site's top folder. A section of
a site can have a sitemap of its own, so while the scan runs it also looks
where the pages point: a sitemap a page links to, and the folder a page names
as its site's home (every WordPress page names one), up to 50 folders. Last,
it tries the usual names in up to 10 of the top folders its pages are in. It
goes on reading sitemaps for up to 3 minutes after the page limit is reached,
without testing more pages, so the count of pages found does not depend on
when the limit was reached. The pages links lead to come first; the pages only a sitemap lists
are tested after them, if the page limit leaves room. Continue scan can visit
the ones the page limit left out. A scan that signs in does not read the
sitemap. A page found only through the sitemap is marked that way in the
scan's data.

### Pages found but not visited

Pages in the [scope](#scope) that a scan learned about but did not test.
They are part of "Pages found". "How this scan ran" on the report counts them
by reason: over the page limit, beyond the link depth (more clicks from the
start page than the scan was set to follow), blocked (the site's robots.txt
asked scanners to stay out, or it is a link a scan never follows, such as
Sign out), or not reached before the scan ended (it was stopped or failed).
A scan that signs in also never follows a link whose address can hold a
secret, such as `?token=` or `?state=`, because such a link can change
something. "How this scan ran" gives counts only, not a list. Reports from
before these pages were counted say "Not recorded".
[Continue scan](#continue-scan) can visit the pages a scan did not reach and
add them to the same report.

### When a scan does not complete

How a scan that did not complete ended, as the Reports list shows it:

| Status | What happened | What you can do |
| --- | --- | --- |
| Stopped | A person pressed Stop. The scan stops visiting pages, and the report keeps what it found. | **Continue scan**, under "Pages visited", visits the pages it found but did not visit. **Scan again** makes a new report. |
| Not finished | Axcess closed during the scan. The pages it had not reached yet are kept. | Usually nothing: the scan carries on by itself when you open Axcess (since 2026-12-22). If it does not, **Continue scan** carries on the same report. |

A scan that used a sign-in does not carry on by itself, because Axcess
never keeps your sign-in. The Reports page shows it above the table, with
**Continue scan**: sign in again, and the scan goes on. A scan also stays
"Not finished" when Axcess crashed before that run had finished a page.

Both are still reports when they saved a page. **Scan again** always makes
a new report: it never continues an older one (since 2026-11-20). When a report is continued, Axcess also checks the
files it had not finished checking, and files the version that started the
report could not open yet (such as Google Docs before 2026-11-18).

### Continue scan

Adds to a report the pages it found but did not visit and the documents it
did not check, without starting a new report (since 2026-12-18). It is
offered under "Pages visited" in the report summary, under "Could not
check" on the Documents tab, and in the Reports list for a report that is
[not finished](#when-a-scan-does-not-complete). Each shows only when the
report has something left to visit or check: pages over its page limit,
beyond its link depth, or not reached before it ended, and documents over
its document limit, not checked before it ended, or whose download got no
answer in time, and Google files that need a Google sign-in. Pages that
could not be loaded are tried again when trying again may help: no answer,
a busy server, or a [bot check](#bot-check) (since 2026-12-19). A page that
the scan stopped in the middle of is "not fully checked yet": this run does
only the checks that are left there (since 2026-12-25). Sitemaps
the report's pages point to that no run read yet (the scan was stopped, or
reached its sitemap limits) are read first, and the pages they list are
visited (since 2026-12-19). It is one sentence that ends with the
action, such as "72 pages not visited yet, continue scan." (since
2026-12-19), and it looks like a link but opens a dialog.

Continue scan opens a dialog. You choose whether to visit the pages, check
the documents, or both, and the limits for this [run](#run): "Maximum
pages to add", "Maximum link depth" and "Maximum documents to download".
"Maximum pages to add" starts at the number of pages waiting, or at the
report's page limit when that is higher (since 2026-12-19). You can also
turn on "Sign in to Google for Google files" (since
2026-12-19): a Google window opens first, you sign in, and the run checks
the Google files that need a sign-in. The report then counts as made with
a sign-in, for the `axcess` command and AI agents (Settings, "Reports made
with a sign-in"). The dialog lists the pages the report saved but could not
scan, by [reason](#pages-not-reached), and whether this run tries them again
(since 2026-12-19). You can also choose the "Scanning browser window" for
this run: with a window, the scan waits for you to pass a
[bot check](#bot-check). Every
other setting stays the report's own (its checks,
WCAG version, scope and browser name), because the report's evidence so
far was gathered with them. For a report made with a sign-in to the site,
Continue scan opens the sign-in window again first (since 2026-12-22).
Before that, such a report could not be continued. The command is `axcess scan continue`, with
`--google-sign-in` for the Google sign-in and `--browser-window` for the
window.

### Run

One time a scan ran for a report. A report has one run, and one more each
time [Continue scan](#continue-scan) carries it on. Each run has its own
limits: "Maximum pages to add" counts only the pages that run adds. When a
report has more than one run, "How this scan ran" lists them in place of
the page limit and link depth: when each started, its limits, how many
pages it added, and how it ended. The Reports list's "Scanned" column shows
when the latest run ended.

### Waiting to start

A scan started while another scan runs (since 2026-12-19). Axcess runs one
scan at a time, so the new scan waits in line and starts by itself when the
scans before it end, whether they finish, are stopped or fail. Before this,
Axcess refused the second scan.

- New scan, Continue scan and "Scan again with faster settings" all wait
  this way. A scan that uses a sign-in (a sign-in scan, or "Sign in to
  Google for Google files") does not wait: its sign-in waits in a window
  for you, so you start it when no scan is running or waiting.
- A waiting scan has no report yet. It gets its report number when it
  starts. A Continue scan's report stays as it is until then.
- The Reports page lists waiting scans under the scan that is running, in
  the order they will start, each with **Cancel scan**. A running scan's
  page names the scan that starts next.
- Up to 10 scans can wait at once.
- If you quit Axcess, it keeps the waiting scans, and the first one starts
  when you open Axcess again (since 2026-12-22). The one exception is a
  scan with a user name and password in its start address: Axcess never
  saves the password, so it forgets that scan if you quit before it starts.
  Its bar says so.
- A scan that is running when you quit carries on first when you open
  Axcess again, in the same report. If it uses a sign-in, it waits for you
  instead (see [When a scan does not
  complete](#when-a-scan-does-not-complete)).
- Stopping the running scan starts the next waiting scan. The stopped scan
  does not carry on by itself.

The commands are `axcess scan waiting` and `axcess scan cancel-waiting`.

### Waiting for connection

A running scan's status while the site it is scanning does not answer,
which usually means the computer lost its internet connection. The scan
is paused, not stopped:

- The page that could not load goes back to the list of pages waiting to
  be checked. It is not counted as a page that could not be loaded.
- An image or document (such as a PDF) that a page was downloading when
  the connection was lost is downloaded again once it is back, instead of
  being left out of the report or listed as a broken link.
- Axcess checks every 10 seconds whether the site answers. It checks by
  opening a connection to the site's start address, without sending any
  request. It does not contact any other service.
- When the site answers, the scan goes on by itself, checks the pages it
  put back, and downloads again the images and documents that were cut off.

The scan waits as long as it takes. **Stop scan** ends it as usual.

This applies only to a site on the internet, and only after one of its
pages has loaded. An image or document that fails with an answer from its
server (such as "not found") is a broken file, not a lost connection, and
is recorded at once. A site on your own network (such as `192.168.1.20`,
`localhost` or a `.local` name) is not held: losing the internet does not
cut you off from it, so a page there that fails is recorded at once. A
scan whose first page never loads fails at once too, so a mistyped
address does not wait forever.

### Pages not reached

Pages the scan tried but could not load, which the report summary counts
under the number of pages visited ("3 pages could not be loaded"); a page
that answered with an error, such as "Sign-in required", is listed with that
status instead.

A page that gets no answer, or an answer that means "not now" (a busy
server, "too many requests"), is tried up to 3 times in a scan (since
2026-12-19). It waits 20 seconds before its second try and 60 before its
third, or as long as the site asks (its Retry-After answer, up to 2
minutes). Other pages go on meanwhile. After the third try it is saved as
not loaded, and [Continue scan](#continue-scan) tries it again.

"Pages visited" says why each of these pages was not scanned: blocked by a
[bot check](#bot-check), sent to a sign-in page, the site did not answer in
time, Axcess could not connect to the page, the site asked Axcess to slow
down (too many requests), a server error, or page not found. The Continue
scan dialog counts them by the same reasons. Pages the scan skipped because the site asked scanners to stay
out (its robots.txt file) are counted under
[pages found but not visited](#pages-found-but-not-visited); pages outside the
[scope](#scope) are not counted at all.

### Bot check

A page some sites show in place of the page asked for, to tell people from
programs, such as Cloudflare's "Just a moment...". It usually answers with
an error code (HTTP 403 or 503), and sometimes with an empty page and a code
that looks like success (HTTP 202, Amazon's firewall). Axcess names the
service when the page or its answer does (Cloudflare, Amazon's firewall (AWS
WAF), DataDome). It waits up to 15
seconds for the check to clear by itself.

If it does not, and the scan has a browser window ("Scanning browser
window" set to Shown or Open but minimized), the scan waits for you (since
2026-12-22). Its status is "Waiting for you". The window comes up with the
page in front: pass the check there, and the scan goes on by itself. No other
page is started meanwhile. Axcess does not answer the check. Some checks do
not accept a browser that a program controls, even when a person answers. If
you cannot pass one, press "Skip bot checks" on the scan's page (or run
`axcess scan skip-bot-checks`): the scan goes on and does not wait at another.

A page a bot check stopped, because you skipped it or because the scan was
Hidden, is listed as "Blocked by a bot check", and Continue scan tries it
again.

### Scope

The part of a site a scan may visit: pages under the address you start from,
such as everything under `www.example.edu/admissions/`. A page limit and a limit
on how many links deep the [crawl](#crawl) goes also apply.

### Wildcard

A `*` in the site name of the address, to scan several sites in one scan.
It works as in a file name: `*` stands for any text, `?` for one character,
and `[12]` for one character from a set.

- `*.bus.umich.edu` scans `bus.umich.edu` and every site under it, such as
  `rossweb.bus.umich.edu`.
- `bus*.umich.edu` scans `bus.umich.edu`, `business.umich.edu` and other
  sites whose names start with "bus".
- `*.bus.umich.*` ends in `.*`, which stands for any ending, such as `.edu`,
  `.com` or `.co.uk`. Axcess warns that sites with other endings may belong to
  other organizations.

Write out the organization's name: `bus*` or `*.edu` alone would match
websites run by anyone, so Axcess does not accept them. Wildcards go in the
site name only, not in the rest of the address.

The report is listed and named by the address with wildcards, such as
`*.bus.umich.edu`, as a site of its own. Compare reports compares it only
with other reports of that same address.

### Site to start at

The one site a scan with a [wildcard](#wildcard) begins from. Axcess asks for
it when the address names no single site, such as `bus*.umich.edu`; the site
must match the address. For `*.bus.umich.edu`, the scan starts at
`bus.umich.edu`, or at `www.bus.umich.edu` if `bus.umich.edu` has no website.

### Page state

How a page looks at one moment: "At page load", or after a control is used,
for example after a menu opens. Problems that appear only after a click are
labeled "After clicking" with the control's name, so you can reproduce them.
Developers call this a DOM state (the DOM is the browser's live copy of the
page).

### Click-Through

The part of a scan that opens menus, tabs, dialogs, and other controls to find
what is behind them. Axcess checks the page again in each new
[page state](#page-state) it reaches, and adds the pages the controls lead to,
if the scan covers them. It is on by default. On the New scan form it is **Open
menus, tabs, and pop-up windows (Click-Through)**, under **Pages to scan**.

Click-Through presses buttons but stops what they send to the site. Some pages
open only after a button sends something, such as an online homework after
"Launch" and "Continue". To reach them, turn on **Let the buttons it presses
send anything**, under Click-Through. It is off by default, because Axcess then
blocks nothing a button sends, to this site or another, except signing out: a
press can start, change, or delete something. Use it only on a site you own, a
test site, or a test account.

Axcess never signs out, with that switch on or off. It does not press a button
named "Sign out", "Log off", or "Exit", and it does not follow a link to sign
out. In a [sign-in scan](#sign-in-scan) it also blocks every request that would
sign you out, whichever page or button sends it. It knows such a request by its
words, such as `/logout` or `action=logout`. A site that signs you out without
saying so in the button or the request can still do it.

With it on, Axcess still never presses buttons with words such as Submit, Save,
Delete, or Pay in their names. It adds each page a button opens to the scan, if
the scan covers that page's site. It also goes through that page right away, in
the tab where it opened, and presses its buttons too, because some sites show a
homework or a question only there. The report keeps these as page states of the
page the scan started from. Some buttons open a new tab by sending a form, as a
course does for its eBook. Axcess finds out that page's address and adds it to
the scan, but stops as soon as the tab would leave the sites the scan covers.
With **Open but minimized**, the scan does not find these pages. It also leaves
alone buttons that would act on the account or use up something: "Check my
work", "Turn in", "Finish", "Hint", "Renew", "Free trial", "Chat", and the
language menu, and the common words for sending, saving, deleting, and paying
in Spanish, French, and German. It cannot know every name: a button called
"Yes" or "Complete" is pressed.

### Browser the site sees

The browser name a scan sends to the site with every page request. Developers
call it the user agent. By default Axcess sends Chrome's name, with the
version of Chrome it runs and this computer's system ("Chrome on this
computer"), so the site serves the page a visitor in Chrome gets. Some sites
show a different page, or block scans, when a scanner names itself. On the
New scan form, under **Speed and browser window**, you can choose Axcess's
own name instead, so the site can see that a scanner is visiting, or another
browser, such as Safari on iPhone, or type your own. (Until November 2026
Axcess sent its own name by default.)

Only the name changes. Every page still opens in Chromium, so a site that
checks what the browser can do may still tell. The site's robots.txt rules
for Axcess still apply. In a sign-in scan, the sign-in window sends the
same name, so the site sees one browser throughout.

## Accuracy

### False positive

A result that turns out not to be a real problem. Answer **No, not a problem**
in the page inspector, or set the [status](#status) **Not a problem** with a
short reason. Axcess keeps that decision with the report. The Excel files then
do not mention it, and the written report moves it out of its worklist.

### Zero false positive goal

Our goal is that nothing Axcess marks [Mostly sure](#mostly-sure) is a false
positive, which is why only rule-engine failures go there and every other
check waits for a person. A [Measured](#measured) result is shown beside
them, under its own name, and still waits for a person before it is reported. It is a goal, not a guarantee, so confirm each
Mostly sure issue on the page before you report it.

## Testing methods

### Automated testing

Checks a program runs on its own, such as a rule engine or a browser
measurement. They are fast and consistent, but they only test what a machine
can measure.

### Manual testing

A person checks the site directly, for example using only a keyboard or
listening with a [screen reader](#screen-reader). Many WCAG success criteria
can only be judged this way.

### Screen reader

Software that reads a page aloud, or shows it on a braille display, for people
who are blind or have low vision. JAWS, NVDA, and VoiceOver are common screen
readers.

### Rotor (VoiceOver)

VoiceOver's list of page parts on a Mac, such as headings, links, and
landmarks. Open it with Control + Option + U, then press Right Arrow to move
from one kind of part to the next. NVDA on Windows has the same kind of list,
called the Elements List (NVDA key + F7). Issue guidance for landmark,
heading, and link issues gives the full steps for both.

### Keyboard focus

The item a keyboard user is on right now, usually shown with an outline.
Pressing Tab moves focus to the next link, button, or form field.

### Axcess and manual testing

Axcess speeds up manual testing by finding the machine-testable problems and
pointing you to the pages, elements, and states that need a closer look. It does
not replace manual testing, because many success criteria have no automated
check at all; [What Axcess checks](https://lsa-mis.github.io/axcess/coverage/)
lists them.

## Checks and tools

### Rule engine

Software that tests a page against a fixed list of machine-testable rules.
Axcess runs [axe-core](#axe-core) by default and can also run, or instead run,
[Siteimprove Alfa](#siteimprove-alfa).

### axe-core

The open-source rule engine from Deque Systems. By default, Axcess runs a
bundled copy on every [rendered page](#rendered-page). When axe-core cannot
decide a result by itself, such as the contrast of text over an image, it
reports "needs review", and Axcess puts that result [Not sure](#not-sure), as
its own issue type ending ", a person must decide".

### Siteimprove Alfa

Siteimprove's open-source rule engine, built on [ACT rules](#act-rule), which
Axcess can run on your computer alongside or instead of axe-core. When Alfa
cannot decide a result by itself, it reports "cannot tell", and Axcess puts
that result [Not sure](#not-sure).

### ACT rule

An accessibility test written in the Accessibility Conformance Testing format
from the W3C (the group that publishes WCAG), precise enough that different
tools can run it the same way.

### Browser check

A check that measures how a page behaves in a real browser, such as resizing it
to phone width or pressing Tab through it. Most of its results are marked
[Measured](#measured). Four are marked [Not sure](#not-sure): the
reading-order check, because a vision model judges it, and the three checks
named under [Measured](#measured) that are not yet trusted. The
[form error check](#form-error-check)'s clear failures are
[Mostly sure](#mostly-sure), and its unclear ones Not sure. The
[motion check](#motion-check) marks a video Not sure when it cannot tell
whether a button pauses it, or whether the video starts by itself.

### Motion check

A check for video that plays by itself, and for scrolling text (marquee), with
no way to pause it (WCAG 2.2.2). It also finds sound that plays by itself for
more than 3 seconds with no way to stop it or turn it down (WCAG 1.4.2). In the
app it runs only when you turn on **Check motion and animation**.

- A video starts by itself when its page code says so (`autoplay`), or when a
  script starts it before anyone presses a key or scrolls.
- A video of 5 seconds or less is reported only when it repeats. WCAG allows
  movement that stops within 5 seconds.
- Axcess judges only a video that shows. A slideshow can play the videos of all
  its slides at the same time, and a closed panel can hold a video too. Look at
  the other slides, and open the panels, yourself.
- A video with a pause button is not reported. The button must say pause or
  stop, and people must be able to see it and reach it with the Tab key. It
  must be on or beside the video, or linked to it in the page code
  (`aria-controls`). Axcess does not press it, so check that it works.
- A video with no such button is marked [Measured](#measured).
- Sometimes something else on the page may pause the video. Then the result is
  marked [Not sure](#not-sure) and names it. For example, the Tab key does not
  reach it, its name does not say pause, or it is a link within the page. Press
  it to find out.
- Sometimes a video is first found playing after Axcess has moved through the
  page for its other checks, such as the keyboard check. That may have started
  it, so the result is marked Not sure. Open the page, and see whether the
  video starts when nobody asks for it.
- Scrolling text is marked [For information](#for-information), because Axcess
  does not measure how long it moves. Check it yourself.
- It does not look for flashing. Content that flashes more than three times in
  a second can cause a seizure (WCAG 2.3.1), so check for it yourself.
- It misses other movement, such as a carousel, an animated picture (GIF), or an
  embedded YouTube or Vimeo video.
- It misses a video further down a page that starts only when you scroll to it,
  as most silent ones do. The check looks at the page from its top. Scroll down
  and look for yourself.
- It finds sound only in an `<audio>` element. It misses sound that a script
  makes (Web Audio), that an embedded player makes, or that comes from a video
  which does not show. Listen for it yourself.

### Form error check

A check for forms that show an error without saying in words what is wrong
([error identification](#error-identification), WCAG 3.3.1). It presses each
form's submit button once, with nothing typed. By default it stops the form
from being sent, so a form that only the site's server checks is counted as
could not judge. On New scan you can choose instead to let it send a form to
the site when every field is empty, and check the page the site sends back:
use that only on a site you own or a test site, because the site may still
act on an empty form, for example by emailing a blank message to someone. It
never presses sign-in, payment, search or delete forms, and it checks only a
form's first step. Each result comes with a picture of the form before and
after the press. A clear failure is marked [Mostly sure](#mostly-sure): a
field marked in error, or a general error message, and no text that names the
field and says what is wrong. An unclear one is marked [Not sure](#not-sure),
as "Form may show an error without describing it in text": for example a
"Required" hint that only turns red, or a message only screen readers get.
Reports made before 5 November 2026 mark every result Not sure. In the app it is on by
default for public websites (**Check that forms describe their errors**,
under **Checks** on New scan). In a [sign-in scan](#sign-in-scan) it is off unless
you turn it on, because there it presses each form as the person who signed in.

### Page code check

A check that reads each page's code (the [rendered page](#rendered-page)'s
DOM) for problems the [axe-core](#axe-core) rule check does not look for. It
runs right after axe-core, reads the page only as it loaded (not after
clicking), and changes nothing on the page. Each problem it finds is its own
[issue type](#issue-type), and each one says how sure Axcess is. It is on by
default (**Check the page code for problems the rule check misses**, under
**Checks** on New scan), and it also runs in a sign-in scan made in the app.
It looks for:

- a form field whose only name is its placeholder text, the hint inside the
  field that disappears when someone types (WCAG 3.3.2). Marked
  [Mostly sure](#mostly-sure).
- a label whose `for` value matches no field, so the label is tied to
  nothing (WCAG 1.3.1). Marked [Mostly sure](#mostly-sure).
- a `title` on a link, button or field that repeats its visible text, so
  some screen readers read the words twice. A [best practice](#best-practice),
  not a WCAG failure. Marked [For information](#for-information).
- a short line of text that is bold or large, on its own line, with more
  content after it, but that is not marked up as a heading (WCAG 1.3.1). This
  is a guess from the text's style, so it is marked [Not sure](#not-sure),
  and at most 20 are reported a page.

### Creation date

The day a document says it was first created, in the Documents table. Axcess
reads it from the file itself: a Word or PowerPoint file's document
properties, or a PDF's document information or XMP metadata. It is not the
day the file was posted on the site, because a file copied from an older one
keeps the older date, and it is only as right as the clock of the computer
that made the file. A Google Doc, Sheet or Slides file carries none, so its
date is **Not known**, as it is for a file Axcess could not open and for a
report made before Axcess version 0.2.12. The exception: a scan with
**Google sign-in** on reads the day Google's File, Details says the Google
file was created, when the account signed in can open that file.

### Document check

The check behind the report's **Documents** tab. While the scan runs, Axcess
records every PDF, Word, Excel, PowerPoint, OpenDocument, RTF and Google file
the scanned pages link to or show inside the page (in a frame, object or
embed), including links that appear only after a click, and files on other
sites. During the scan it downloads each PDF, Word (.docx) and PowerPoint
(.pptx) file once (at most 10 MB each, and at most the scan's "Maximum
documents to download", 200 unless changed, or every one when "Download every
document it finds" is on), checks it on
your computer with no AI, and keeps only the result, in the background while
the scan goes on to the next page. A Google Doc or Google Slides file is
downloaded as the Word or PowerPoint file Google exports, and checked as
that; Google Sheets are not downloaded (Google asks scanners not to). A link to
a document is never visited as a page, so documents take no part of the page
limit and do not appear in Pages visited. A scan stopped part way keeps the
results for the files it reached. In code these are called *linked files*, because in the crawler a
"document" means a web page.

A PDF is marked [Mostly sure](#mostly-sure) when it fails one of these:

- not tagged: it has no structure tree, so a screen reader cannot tell
  headings, lists and tables apart (WCAG 1.3.1);
- no text a screen reader can read: no page of the first 50 has text, as in a
  scan saved as pictures (WCAG 1.1.1);
- its security settings forbid copying text for accessibility;
- no document title (WCAG 2.4.2, technique PDF18);
- no language set (WCAG 3.1.1, technique PDF16);
- a form field without a name a screen reader can say: no tooltip, or a
  tooltip a script left behind such as "undefined" (WCAG 4.1.2, technique
  PDF12). Only files with form fields get this check;
- a link with no text inside it, so a screen reader can only say "link"
  (WCAG 2.4.4, technique PDF11). Only tagged files with links;
- an image tagged as a figure with no alt text (WCAG 1.1.1, technique PDF1).
  Only tagged files with images. Axcess does not judge whether alt text is
  good, or whether an image is only decoration;
- a formula tagged as one with no alt text, so a screen reader cannot read
  the math (WCAG 1.1.1). Only tagged files with formulas;
- a table cell under the wrong heading: a cell that sits under one column on
  the page but is tagged in another, often a heading over several columns
  tagged as one cell, so a screen reader reads it under the wrong heading
  (WCAG 1.3.1). Axcess compares where each cell's text is on the page with
  the column its tags give it;
- a table whose rows have different numbers of cells, counting merged cells,
  where Axcess did not see a cell out of place: for example a label across
  the table tagged as one cell, or a table past the first 50 pages, whose
  text Axcess does not place (WCAG 1.3.1). Both table checks run only on
  tagged files with tables;
- text a screen reader skips: visible text outside the tags, not counting the
  top and bottom 5% of a page, where headers and footers go (WCAG 1.3.1).
  Only tagged files.

The first five run on every PDF Axcess opens; the other seven were added
from 2026-11-17, so a report made before then did not run them.

A Word or PowerPoint file is marked [Mostly sure](#mostly-sure) when it fails
one of these (Axcess's own rules, modelled on Microsoft's Accessibility
Checker). These checks made no false alarm on the real files we tested
them on:

- images without alt text: a picture, chart, diagram or video with no alt
  text that is not marked as decorative; alt text of only spaces or marks
  counts as none (WCAG 1.1.1). The same check, and the same words in the
  report, as the PDF one, except that in a PDF only missing alt text counts;
- slides without a title (PowerPoint; WCAG 2.4.6);
- no language set (WCAG 3.1.1).

It also lists **possible problems**, which a person must judge and which
never make a file Mostly sure:

- tables without a header row: a table that is a plain grid of at least 2
  rows and 2 columns (no merged cells, no table inside it) whose first row
  is not marked as a header row (WCAG 1.3.1). A person must check whether
  the table holds data: a table that only lays out a form or a page needs
  no header row. Tables with merged cells are not listed, but a person must
  check them too;
- no headings: a Word document that uses no heading style but has a line
  in bold that is a paragraph of its own and one sentence or less, such as
  "Construction Records" (WCAG 1.3.1). A person must check whether the line
  is a heading. Lines in tables, in text boxes and in Word's Title and
  Subtitle styles are not looked at;
- link text that is a web address or "click here" (WCAG 2.4.4);
- heading levels skipped (Heading 1, then Heading 3);
- no document title. Word and PowerPoint show the file name, not the
  title. A Google Doc or Slides deck is not checked for a title at all:
  Google's exports never have one, and its author cannot set one.

A file with no problem that makes it Mostly sure is [Not sure](#not-sure),
even when it lists possible problems: a person must still check its
reading order, how good its alt text is, and its table headers. Every other
file, and any file Axcess could not open, is "Could not check", with the
reason. The document check is on by default in every scan, of a public
website or of a site with a sign-in (**Check the documents the pages link
to**, under Checks on the New scan page). In a scan of a site with a sign-in,
Axcess downloads each file through your signed-in browser, also from other
sites; another site you are also signed in to sees the download as you. While a scan runs, the scanning page's **Document check** column shows it
on each page: the page's document links are found and its files are
checked, each file once; a file on this site that a page links to is checked
in its own row.

### Google sign-in

A New scan setting, "Sign in to Google for Google files", off unless you turn
it on, for a scan with the document check on: a scan of a public website or
a scan of a site with a sign-in. Before the scan, a browser window opens on
this computer for you to sign in to Google. In a scan of a site with a
sign-in, it opens after you sign in to the site, as a second, separate
browser window. The document check then downloads Google Docs and Slides
through that sign-in, so files shared only with signed-in accounts can be
checked, and reads each Google Doc, Sheet and Slides file's creation and
last-changed days from Google's File, Details. It opens only the Google
files the pages link to, as Google's robots.txt allows, one each second, and
changes nothing. The page checks never use this sign-in: in a scan of a site
with a sign-in, they use only your sign-in to the site. When the scan ends,
Axcess signs out of Google and deletes that browser's data.

### Local AI model

An optional AI model that reads text (a language model) or looks at images (a
vision model), running on your own computer. The desktop app runs it in its
own private AI service: the AI program (llama.cpp), which comes with the app,
kept away from the internet. It downloads the models only from **Settings >
AI features**, after you choose a size (Small, Standard or Large). If you [run Axcess from source
code](https://github.com/lsa-mis/axcess#run-from-source) or on a server, it can
use an Ollama you run instead. AI results are never marked [Mostly sure](#mostly-sure)
or [Measured](#measured).

### AI features

Optional model-based suggestions and checks that run on this computer.
You can choose them when the desktop app first opens or in **Settings > AI
features**. Turning AI off keeps downloaded models and saved results, but
stops new model calls and Axcess's private AI service. It does not stop an
Ollama you started yourself. Regular checks and [OCR](#ocr) still work.

### OCR

Optical character recognition: software that reads text inside images. The
desktop app includes the Tesseract OCR engine; if you [run Axcess from source
code](https://github.com/lsa-mis/axcess#run-from-source), install Tesseract
separately.

### Rendered page

A page after the browser has run its scripts and drawn it, which is what
visitors see. Axcess tests rendered pages by default.

## Common problems

### Image of text

Text that is part of a picture instead of real text (WCAG 1.4.5). [Screen
readers](#screen-reader) cannot read it, and people cannot resize or restyle it.

### Keyboard trap

A spot where [keyboard focus](#keyboard-focus) gets stuck and Tab or Shift+Tab
cannot move it away (WCAG 2.1.2). People who do not use a mouse are stranded
there.

### Reflow

Content should fit a window 320 CSS pixels wide (about a small phone, or a
desktop browser zoomed to 400%) without scrolling sideways (WCAG 1.4.10). A CSS
pixel is the browser's unit of measure, not a physical dot on your screen.

### Resize text

Text should stay readable, with nothing cut off, when zoomed to 200%
(WCAG 1.4.4).

### Text spacing

Text should not be cut off when a reader increases line, letter, word, and
paragraph spacing (WCAG 1.4.12).

### Focus not obscured

A control that has [keyboard focus](#keyboard-focus) should not be completely
hidden behind something else on the page, such as a sticky header that stays
on screen while you scroll (WCAG 2.4.11).

### Error identification

When a form finds a mistake, such as an empty required field, it should say
in words which field is wrong and what is wrong (WCAG 3.3.1). A field that only
turns red, or a message drawn as a picture, tells nothing to someone who cannot
see the colour or who uses a [screen reader](#screen-reader).

### Target size

Buttons and links should be at least 24 by 24 CSS pixels, or have enough space
around them (WCAG 2.5.8, Level AA). The stricter 44 by 44 CSS pixel size is
WCAG 2.5.5, Level AAA, which Axcess checks only when Siteimprove Alfa runs at
Level AAA.

## Using Axcess

### Sign-in scan

A scan of pages behind a sign-in. Axcess opens a browser window, you sign in
yourself (including any two-factor step), and Axcess then scans the site as
you, signed in, without ever seeing your password.

Until you select **I'm signed in, start scan**, it is a sign-in in progress,
not a scan: it has no report number and is not in Reports. If you close the
sign-in window first, Axcess keeps your sign-in in memory for 30 minutes.

### Rescan comparison

Two reports of the same [scope](#scope) lined up on the **What changed**
page, with each [issue type](#issue-type) marked New, No longer found,
or Still found. A report's **Compare reports** view shows the two reports
side by side and links to it. No longer found means only that the later scan did not
find that issue type again. It is not proof of a fix, so check the page
yourself before you mark its occurrences Fixed.

### AI suggestion

A fix that the local AI model suggests for one [occurrence](#occurrence),
when you press **Suggest a fix (AI)** on a page's details. It has a view for
developers (element code before and after) and a view for content editors
(steps and text to paste). It is written on this computer and can be wrong,
so check it before you use it. It is off unless an administrator turns it
on. See [AI fix suggestions](./ai-suggestions.md).

### Draft export

An export downloaded from the app before expert review is finished. The app
marks it DRAFT in the file name and inside the file, and so does
`axcess report export`. Files from the older `audit export` command are not
marked.

### Redacted copy

An export downloaded with **Remove private details (redact)** turned on in
the **Export report** menu. Axcess replaces likely private details in the file
with "[redacted]": form field values, email addresses, phone numbers, card and
ID numbers, and secret codes (tokens) in web addresses and page code. Element
locators, check names, WCAG criteria and page addresses stay, so a developer
can still find and fix each problem. The file name ends in `_REDACTED`, and a
notice inside the file says the same.

Redaction is best effort. It can miss names and other private text, and it
does not change text inside images, so pictures are left out. It changes
only the download: the report in Axcess keeps everything. Check the file
before you share it.

Element locators (CSS selectors) are kept whole, so that each still finds its
element. A locator that quotes a value from the page, such as
`input[data-owner="jane@example.com"]`, therefore still shows that value. The
same value is replaced everywhere else in the file. The fix brief for a coding
agent is the exception: it redacts inside locators too, and tells the agent
when a locator is no longer exact.

### Configured search

An optional scan setting, **Use a search box to find more pages**, that types
a sample search you choose and tests the result pages it finds.
[Single-page apps and search scans](spa-search-scans.md) explains how to set it
up.

### Written report

A narrative report of every result, as a plain text file with headings
(Markdown format). It left the **Export report** menu in December 2026,
because it also holds results nobody has checked.
[Other files, for scripts and other tools](reading-your-report.md#other-files-for-scripts-and-other-tools)
says how to get it.

### LSA audit report

The Excel file you download as **LSA audit report (Excel)** from the
**Export report** menu. It is the audit report form of the University of
Michigan College of Literature, Science, and the Arts (LSA), filled in from
one report. It lists only the problems a person confirmed (see
[Checked by a person](#checked-by-a-person)). It has the LSA Web
Accessibility Team's cover sheet, a summary, a sheet for a tester (Issues
Overview, one row for each issue type) and a sheet for an AI agent (AI agent
data, one row for each place). An issue type with more
than three confirmed problems, or with pictures to show, also gets a sheet
of its own, which lists them all. Its texts are short: Axcess has the full
guidance. Each row links a page about its WCAG criterion, or about its
[best practice](#best-practice) when it has none. It shows each image with a
confirmed problem, when the scan saved it, with a link to the original and the
alt text the [local AI model](#local-ai-model) suggested, when there is one. Its
About this file sheet says what the scan covered and what the
file left out. Before you give it to an AI agent, download it as a
[redacted copy](#redacted-copy). Until December 2026 this download was
**Issue types with fixes (Excel)**, a workbook with a tab for each issue
type.

### Local-first

Axcess stores your reports on your computer, has no account, and sends no usage
data back to us (no telemetry). It connects to the site you scan, and the
desktop app checks GitHub for updates.
