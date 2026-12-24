# Plan: comparing Axcess with Siteimprove, axe DevTools and WAVE

Written 2026-12-07. This is a plan. Nothing in it has been run: no tool has
scanned a page for it, and no number in it is a result.

## Main point

We run four tools on the same pages. Two people then judge every result,
without seeing which tool reported it.

The pages are three sites LSA runs (one built with WordPress, one with Adobe
Experience Manager (AEM), one on GitHub Pages) and the test pages in
`tests/fixtures/tool_comparison/`.

The real sites give the numbers that count. The test pages give the one thing
real sites cannot: a known answer, so we can count what a tool missed. Their
score is always reported second and named "on pages we wrote"
([AGENTS.md](../../AGENTS.md), "Building a check: real pages first").

No result from any of the four tools shows that a site meets WCAG.

## What the evaluation is for

| Purpose | What it produces | Done when |
| --- | --- | --- |
| Find Axcess's gaps | A list of confirmed problems another tool found and Axcess did not, and of Axcess results the judges called false alarms. | Each gap is a task in the Asana tracker that names its examples. |
| Publish a comparison | Numbers for the public coverage page or the white paper. | The vendors' terms are read, the developer has approved each number and its wording, and the method and limits are published with them. |
| Make the case inside LSA | A short summary, with real examples, of what Axcess adds next to Siteimprove and what it does not do. | A two-page summary with screenshots of confirmed problems. |
| Test the coverage table | A verdict for each cell of the public table "Where Axcess fits next to Siteimprove and axe DevTools". Today that table rests on vendor documentation, checked in September 2026, not on running the tools. | Each cell is marked "matches what we saw", "differs" or "not tested". |

The target date is set after the pilot (step 16), when we know how long one
page takes.

## Decisions already made

The developer made these on 2026-12-07.

| Question | Decision |
| --- | --- |
| Sites | Three sites LSA runs: one WordPress, one AEM, one GitHub Pages. All three are already in the Siteimprove account. |
| Siteimprove | The platform, which crawls a site from the cloud. Not the browser extension. |
| axe DevTools and WAVE | The free browser extensions. |
| Who decides whether a result is right | Two people judge every result. There is no separate audit by hand. |
| Planted test pages | Part of the evaluation. Published unlisted, so that Siteimprove's crawler can reach them. |
| Axcess settings | Two scans: the default settings, and every check on. |
| WCAG | The main numbers use WCAG 2.1 Level A and AA. Problems that only WCAG 2.2 covers are a separate line. |
| Also measured | The pages each crawler finds, time and effort, what only one tool does, and how usable the reports are. |

## What the numbers can and cannot say

These limits shape the wording of every result, so they come before the
steps.

1. **Real pages have no answer key.** The judges see only what some tool
   reported. So we can say how often each tool was right, and what share of
   the confirmed problems each tool found. We cannot say what all four tools
   missed. Never write "Axcess finds N% of accessibility problems".
2. **Only the planted pages can count misses**, because every problem on
   them is listed. They are pages we wrote, in a session that knows how
   Axcess's checks work. Their score comes second and is named for what it
   is.
3. **Three sites are three examples.** With one site for each platform, a
   difference between sites may come from the theme, the content or the
   people who built it. Do not write "on WordPress sites, ...".
4. **Pages of one site share a template.** One problem in a shared header
   shows up on every page. Report both occurrences and distinct problems, or
   one template problem will decide the result.
5. **The two extensions test one page, as a person left it.** That is how
   they work. Score "At page load" and "After clicking" apart, and say when a
   person opened the page state for the tool.
6. **The judges work on Axcess.** Hiding the tool's name lowers the bias. It
   does not remove it: a judge who ran the tools has seen some results, and
   some results give their tool away.
7. **Siteimprove's results depend on the account.** Its settings and add-ons
   change what it reports. Write them down, and do not present the result as
   what every Siteimprove customer sees.
8. **Tools change.** Every number names the tool's version and the date.

## The four tools, as they are used here

| Tool | How it is used | What it tests | Opens page states by itself? |
| --- | --- | --- | --- |
| Axcess | Two scans of each site from the New scan form | A whole site, from a start page | Yes, with Click-Through |
| Siteimprove | The platform's own crawl of each site | A whole site, from the cloud | To confirm. The public coverage page says "Not automatically", from vendor documentation |
| axe DevTools | The free extension, run by a person | One page, in the state the person leaves it | No |
| WAVE | The free extension, run by a person | One page, in the state the person leaves it | No |

So there are two comparisons:

- **Problems found**, on a fixed set of pages: all four tools.
- **Pages found**, on a whole site: Axcess and Siteimprove only.

Axcess has no option to scan a fixed list of pages (checked: the options of
`axcess scan start`). It starts from one address and follows links and the
sitemap.
So the set of pages is picked from pages both crawlers reached (step 20).

## Steps

### Part 1. Set up (no scanning)

1. **Name the people.** Two judges. A third person to run the tools is
   better, because then neither judge has seen a result before judging. If
   the judges also run the tools, say so in the report. Name each site's
   owner too.
2. **Write down the three sites.** For each: its address, its platform, its
   owner, its name in Siteimprove, and how many pages Siteimprove lists for
   it. The evaluation covers public pages only, not pages behind a sign-in.
3. **Fix the Axcess version.** Use one version for every scan: a commit of
   `main` or a released desktop app. Write it down. Numbers we publish belong
   to that version.
4. **Record every tool's version and settings** in one table: the Axcess
   version and its copies of axe-core and Alfa; the axe DevTools extension
   and the axe-core version it shows; the WAVE extension; for Siteimprove,
   the date, the WCAG setting, the crawl settings and the add-ons the account
   has. Also the browser and its version.
5. **Set every tool to the same target: WCAG 2.1, Level A and AA.** This is
   Axcess's default (`--wcag-version` in `src/audit/cli.py`). Axcess's rule
   check also runs axe's best-practice rules, so leave best practices on in
   axe DevTools and keep those results on their own line. To confirm in the
   pilot: how Siteimprove and WAVE let you limit results to a WCAG version.
6. **Agree the judging rules in writing**, before anyone sees a result. They
   are in "Judging rules" below. Change them only after the pilot, never
   during the main run.
7. **Read each vendor's terms of use** for any limit on publishing test
   results or comparisons that name the product. Nobody has read them yet.
   Until this is done, treat every number as for use inside LSA, and keep the
   tools' raw results out of this repository.
8. **Get the go-aheads.**

   | From | For what |
   | --- | --- |
   | Each site's owner | Two Axcess scans of the live site, and a quiet time to run them. Tell them what a scan does (below). |
   | The developer | Each scan of an outside address before it starts (AGENTS.md, "Verification"), and publishing the planted pages (step 11). |
   | The Siteimprove administrator | Adding the planted pages' address as its own site, and starting a new crawl of each site on the day we test it. |
   | The developer | Downloading the local AI models, if this computer does not have them. The "every check on" scan needs them. |

   What an Axcess scan does on a live page, from the code and
   [Form error check](form-error-check.md):

   - It sends at most 2 requests a second to each host by default
     (`default_rps` in `src/audit/config.py`).
   - Click-Through operates controls on the page. Its network guard blocks
     every request that could change anything, and every page navigation.
   - The form error check presses each form's submit control once, with
     nothing typed, inside that guard. It never presses a sign-in, payment,
     CAPTCHA or search form, or a form for a sensitive action such as Delete,
     Pay, Donate or Unsubscribe. Leave its option to send empty forms off.

### Part 2. The planted pages (a known answer)

The pages and their answer key are in
[`tests/fixtures/tool_comparison/`](../../tests/fixtures/tool_comparison/README.md).
The key has 133 rows: 111 planted failures, 18 controls that are built
correctly, and 4 advisory rows. Of the failures, 104 belong to WCAG 2.1 or
2.0, and 7 to WCAG 2.2 only. The files are not committed yet.

9. **Both judges walk the key by hand, each on their own.** Follow
   `how_to_see_it` for every row and fill in `confirmed_by`. Until then a row
   is a claim, not a confirmed failure. Where a row and the page disagree,
   the page decides: mark the row disputed and do not score it. No screen
   reader has been used on these pages yet, so use one for the rows about
   what is announced.
10. **Commit the pages**, with the key as the two judges left it.
11. **Publish the pages unlisted, at their own address.**
    - Do not put them inside a site Siteimprove already scores. 111 planted
      failures would lower that site's score and mix test data into its
      reports. A small repository with its own GitHub Pages address would
      work.
    - Add a `noindex` robots tag to each page. None of the three pages has
      one today. Do not use a robots.txt rule: Axcess obeys robots.txt, and
      Siteimprove's crawler may too (to confirm).
    - Keep the notice at the top of each page. Note the new tag in the
      fixture README, and keep the answer key unchanged.
    - Give each crawler the start address directly. No other page links to
      an unlisted page.
12. **Check that both crawlers reach all three pages**, including the map
    page inside the frame, before any scoring.
13. **Run the four tools on the published address.** Use the same address for
    every tool.
    - Axcess: the default scan and the "every check on" scan (step 22).
    - Siteimprove: its crawl of the new site.
    - axe DevTools and WAVE: once at page load on each page, then once in
      each state or set-up the key names. The key names 29 different states
      and set-ups for its failures, such as "After: press Show more courses"
      or "At load, in a window 320 px wide". With two extensions, that is
      about 60 runs by hand.
    - The WCAG 2.2 line: one more Axcess scan with WCAG 2.2 chosen and every
      check on, and one more axe DevTools pass with WCAG 2.2 chosen. Without
      it, Axcess and axe DevTools do not run their WCAG 2.2 rules, and would
      look as if they had none.
    - Read "What the pages will do while you test" in the fixture README
      first: one page traps the Tab key, one plays sound, one form empties
      itself after two minutes.
14. **Score against the key**, by the rules in the fixture README:
    - Match a result to a row by the element's `data-seed` id or the row's
      `where`, for the row's criterion or one in `also_fails` (rule 3 in the
      fixture README). Ten rows need the `where` part: their id is not on
      every element they cover.
    - Count planted failures found, out of 104 for the main number. The 7
      from WCAG 2.2 are their own line.
    - Count false alarms on the 18 controls.
    - List the 4 advisory rows. Do not score them.
    - Score "At load" rows and "After" rows apart. A tool that needed a
      person to open a state gets credit for its rule, not for reaching the
      state.
    - A result that matches no row, by id or by the row's `where` and
      criterion, is not in the key. Both judges judge it like a result on a
      real page (Part 5).

### Part 3. Pilot on real pages

15. **Run the whole method on one page from each site**: all four tools, the
    results sheet, the blind list, both judges. Measure and write down:
    - minutes for each tool run, for recording its results, and for judging;
    - how many results one page gives;
    - how each tool's results come out: an export, or copying by hand. To
      confirm: what the free axe DevTools extension can export, and whether
      the WAVE extension can export at all;
    - Siteimprove's own words for a definite problem and for one a person
      must review;
    - whether a page changed between two tools' runs;
    - where the judges disagreed because a rule was unclear. Fix the rule.
16. **Set the size and the target date from the pilot.** Starting proposal:
    10 pages from each site, 30 in all, and the page states in step 20. With
    3 states for each page that is 30 x 3 x 2 = 180 extension runs by hand,
    before any judging. The three pilot pages are not scored: they were used
    to tune the method.

### Part 4. Real sites: the pages each crawler finds

Axcess and Siteimprove only.

17. **Give both crawlers the same scope**: the same host, the same sections,
    the same pages left out. Write down both tools' scope settings, and
    whether each read the sitemap.
18. **Scan each site with Axcess's default settings** (step 22). Set "Maximum
    pages" above the number of pages Siteimprove lists, so that the page
    limit is not what ends the scan. Ask for a new Siteimprove crawl on the
    same day.
19. **Compare the two page lists.** Write addresses the same way on both
    sides first (one rule for the trailing slash, capital letters, and the
    part after "?" or "#"). Then count the pages in both lists, only in
    Axcess's, and only in Siteimprove's. For each page in one list only, open
    it and write the reason: named only in the sitemap, linked only by a
    script, a file and not a page, a redirect, blocked by robots.txt, over a
    limit, or gone. Count Axcess's "found but not visited" pages apart, by
    their reason. List linked documents (PDF and Office files) apart from
    pages.

### Part 5. Real sites: the problems each tool finds

20. **Pick the pages before looking at any result.**
    - Start from the pages both crawlers tested.
    - Group them by type: home page, section page, article, page with a
      form, list or search results, page with video or sound, page with a
      data table.
    - A script picks at random inside each type, from a starting number we
      write down. Anyone can repeat the pick, and nobody chose pages by hand.
    - Leave out the pilot pages.
    - For each picked page, a person lists every control that opens hidden
      content (a menu, a dialog, a tab, an accordion), before any tool runs.
      The first two in reading order are the "after" states to test.
21. **Keep the timing tight.** Test one site at a time, all four tools on the
    same day, with a new Siteimprove crawl that day. Write the date and time
    of each run. Keep a full-page screenshot from each extension run; Axcess
    keeps its own saved copy. If a page changed between runs, run it again or
    drop it, and say so.
22. **Run Axcess twice on each site, from the New scan form.** Do not use
    the command line: its defaults differ from the form's, and it cannot run
    the rule check (Alfa) or the form error check
    ([Detection pipelines](detection-pipelines.md), "Default state per entry
    point").

    | Scan | Settings |
    | --- | --- |
    | Default | "Public website" as the form opens. Change only the address, the scope and the limits. |
    | Every check on | "Both" as the rule check tool, and every check turned on. "Use a search box to find more pages" only on a site that has a search, once you have set it up. |

    Off by default, so only in the second scan: the rule check (Alfa),
    "Check motion and animation", "Compare image text with alt text (vision
    model)", "AI review of wording", and the search box. Check this list
    against each report's "How this scan ran", which is the record of what
    ran.

    - Keep these scans out of `data/audit.db`. Point the four path settings
      in `src/audit/config.py` (`AUDIT_DATA_DIR`, `AUDIT_DB_PATH`,
      `AUDIT_BLOB_DIR`, `AUDIT_LOG_DIR`) at a folder for the evaluation, and
      confirm in the pilot that nothing is written to `data/`.
    - Each scan is one report. Every result keeps its report number, and
      results from two reports are never added together.
    - Read Axcess's results from the database, which is the source of truth,
      not from an export.
    - As a check on the method, compare the default scan with the same
      checks' results in the second scan. If they differ, the page changed or
      the scan does not repeat, and the report must say which.
23. **Run the two extensions on every picked page**, at page load and in each
    listed state.
    - Use a browser profile with only that one extension on.
    - Use a window 1440 by 900 at 100% zoom, signed out. This is the window
      Axcess scans in (`_DEFAULT_VIEWPORT` in
      `src/audit/crawler/js_fetcher.py`).
    - Treat the cookie banner the same way for every tool: leave it as it
      loads, because that is what a crawler sees.
24. **Take Siteimprove's results for the picked pages**, with the WCAG level
    filters written down.
25. **Record every result in one sheet**, one row for each result:

    | Column | What goes in it |
    | --- | --- |
    | Tool, scan | Which tool, and for Axcess which of the two scans and its report number |
    | Site, page | The page's address |
    | Page state | "At page load", or the control a person or the tool opened |
    | Who opened the state | The tool, or a person |
    | Element | The element locator (CSS selector) and the element code (HTML), or "whole page" |
    | Rule | The tool's own name for the rule or check |
    | WCAG criterion | As the tool gives it |
    | How sure the tool is | The tool's own word (see step 29) |
    | Proof | The export file or screenshot this row came from |

    Keep the raw exports and screenshots in a private folder. The sheet names
    the file for each row.
26. **Build the judging list with a script.**
    - Results on the same page, in the same page state, on the same element,
      for the same WCAG criterion become one candidate.
    - When it is not clear that two results are the same problem, keep them
      apart and mark them for the judges.
    - Hide the tool. Replace each tool's wording with the name of the WCAG
      criterion and what is claimed. Mix the order.
27. **Both judges judge every candidate, each on their own**, by the rules
    below. They do not talk about a candidate until both have judged it.
28. **Compare the judges, then settle.** Report how often the two agreed
    before they talked, as a count and as Cohen's kappa (a measure of
    agreement that allows for agreement by chance). Then the judges meet and
    settle each difference. Keep both first verdicts next to the final one. A
    candidate they cannot settle is "Disputed": listed, not scored.
29. **Show the tools again and score.** First sort each tool's own words
    into two kinds:

    | Tool | Says it is a problem | Asks a person to check |
    | --- | --- | --- |
    | Axcess | Mostly sure | Measured, Not sure |
    | axe DevTools | Issues | Needs review |
    | WAVE | Errors, contrast errors | Alerts |
    | Siteimprove | To confirm in the pilot | To confirm in the pilot |

    Axcess's "For information" results are not claims and are not scored.
    The rows for axe DevTools and WAVE are from memory. Confirm them in the
    pilot.

    Then, for each tool, each site and each Axcess scan:

    | Number | What it means |
    | --- | --- |
    | How often it was right | Of the results the tool called a problem, the share the judges confirmed. The same again for results it asked a person to check. |
    | Share of the confirmed problems found | Of all problems that any of the four tools found and the judges confirmed, the share this tool found. Not the share of all problems on the page. |
    | Found by this tool only | Confirmed problems no other tool reported, with examples. |

    Break each number down four ways:

    - occurrences, and distinct problems (the same template element on many
      pages counts once for a site);
    - "At page load", and "After clicking". For the second, say whether the
      tool or a person opened the state;
    - by WCAG criterion, and for Axcess by check;
    - best-practice results on their own line.

    Give the count beside every percentage. A share of 9 problems is not
    worth a percentage alone.

### Part 6. What only one tool does

30. **Fill in one table from what we saw, not from documentation.** One row
    for each ability, one column for each tool. Each cell is one of:
    - "Seen in this evaluation", with an example;
    - "In the vendor's documentation, not tested here";
    - "Not found". This means we did not see it, not that it cannot exist.

    Rows to start with: problems after a control is used, found without a
    person opening it; text inside images; keyboard traps; focus hidden
    behind a sticky bar; narrow screens and zoom; form error messages;
    motion, sound and reading order; wording judged by AI; linked documents;
    watching a site over time; assigning and tracking fixes in a team; where
    the page content goes (this computer, or a cloud service); the license
    needed. Add a row for anything another tool reported that no Axcess check
    looks for. Pages behind a sign-in are not tested here, so that row can
    only say "not tested".

### Part 7. Test the coverage table

31. **Give each cell a verdict.** The table in `site/src/pages/coverage.astro`
    has 11 rows: Rule check (axe), Click-Through, three for the Zoom and
    layout check, Keyboard check, Focus check, target size, Image text check,
    Motion and reading-order check, and AI review. For each row, take the
    confirmed problems that Axcess check found, on real and planted pages,
    and see whether Siteimprove and axe DevTools reported the same element.
    Mark each of the two cells "matches what we saw", "differs" (say how), or
    "not tested: no confirmed example".
32. **Say what this cannot test.**
    - The axe DevTools column also describes paid guided tests. We use the
      free extension, so those claims stay untested.
    - The Siteimprove column names add-ons. They are tested only if the
      account has them.
    - Target size, and focus hidden by sticky content, are WCAG 2.2 criteria.
      They are tested only where the WCAG 2.2 line was run.
    - The table has no WAVE column. Adding one is a new decision for the
      developer.
33. **Send the developer a list of proposed changes** to the page. Changing
    a public page is its own approved change.

### Part 8. Time and effort

34. **Keep a log while running the tools**, for each tool and each site:
    - time to set up, once;
    - a person's time to start a run and to get its results into the sheet;
    - the time the tool ran with nobody working;
    - anything that stopped the work, and how it was solved;
    - whether a paid license was needed.

    The person running the tools uses a timer. The judging time is logged
    apart, because it is the same for every tool.

### Part 9. How usable the reports are

This part needs other people, so it has its own method. It is a proposal,
and the part of this plan with the most left to decide.

35. **Ask about five people who fix or review accessibility problems** to
    take part: content editors and developers. Nobody who built Axcess.
36. **Give each person the same three confirmed problems**, chosen from
    problems all four tools reported, so every tool has a result to show. In
    each tool's report the person tries to say what is wrong, find the
    element on the page, and say what to change.
37. **Record** whether they could do each, how long it took, a rating of how
    easy it was from 1 to 7, and what they said. Change the order of the
    tools from person to person.
38. **Report it as counts and quotations.** Five people can show where a
    report confuses people. They cannot rank four tools.
39. **Before publishing anything from this part**, ask whether U-M needs to
    review a study that involves people.

### Part 10. Write up and use the results

40. **Write the results** in `docs/internal/tool-evaluation-results.md`, with
    the sheet beside it. Lead with the main point. Give the real-page numbers
    first, then the planted pages as "on pages we wrote". Include the
    versions and dates, the method, the limits above, the judges' agreement,
    and the list of disputed candidates.
41. **Turn each gap into a task** in the Asana project "Axcess – Feature &
    Development Tracker", and only there. Each task names its candidates.
    When a gap is a mistake by an Axcess check on a real page, follow
    AGENTS.md: add a cut-down copy of that page's markup to the test cases,
    confirm it fails on the old code, then fix the check.
42. **Write the two-page summary** for people inside LSA: three to five
    confirmed problems only Axcess found, with screenshots, and as plainly
    the problems Axcess missed. Axcess is described as working next to
    Siteimprove, not in place of it.
43. **Publish only after** step 7 is done and the developer has approved
    each number and sentence. Each published number has its count, the
    tools' versions, the date, and a way to report a mistake.
44. **If Axcess changes because of what this found**, the pages that led to
    the fix become tuning pages. Leave them out of any later score, and say
    how many pages are left.

## Judging rules

Agree these in step 6.

**What is one problem.** One candidate is one element, on one page, in one
page state, for one WCAG criterion. A result about the whole page, such as
its title or language, uses the page as its element. When a tool reports a
group, such as "12 links", split it into one candidate for each element the
tool lists. If it lists none, keep one candidate and note the count.

**The verdicts.**

| Verdict | Meaning | Scored as |
| --- | --- | --- |
| Problem | The element fails the WCAG criterion named, at Level A or AA. | Right |
| Problem, another criterion | A real failure, but of a different criterion. The judge writes which. | Right, with the criterion corrected |
| Best practice only | Good advice, but not a WCAG failure. | Its own line |
| Not a problem | A false alarm. | Wrong |
| Cannot decide | The judge needs something they do not have, such as what an image is for. | Not scored, listed |

**How to judge.**

- Look at the page for every candidate: the live page, or the saved copy if
  the page has changed. A verdict nobody looked at is not evidence.
- Use the keyboard and the browser's own tools. Use a screen reader when the
  criterion is about what is announced.
- Write one line of reason and how you checked.
- When a source and the page disagree, what the page does decides.

## What has to be built

None of this exists yet.

| Piece | What it does |
| --- | --- |
| Results sheet | The columns in step 25, and sheets for versions, pages, each judge, the final verdicts and the time log. |
| Axcess reader | Reads one report's results from the database into the sheet's columns, through the existing query code (`src/audit/web/issues.py`). |
| Page picker | Makes the pick in step 20 from a starting number. |
| Judging list builder | Joins results into candidates, hides the tool, mixes the order (step 26). |
| Scorer | Works out the numbers in steps 14 and 29, and the judges' agreement. |

The results of the two extensions and of Siteimprove are entered by a person,
or from an export if the pilot finds one.

## Still to decide

| Item | Who |
| --- | --- |
| The three sites' addresses and their owners | The developer |
| The second judge, and whether a third person runs the tools | The developer |
| The address for the published planted pages | The developer |
| Where the raw results are kept | The developer, after step 7 |
| Pages for each site, states for each page, and the target date | After the pilot (step 16) |
| Whether to run the WCAG 2.2 line on the real sites too, or only on the planted pages | The developer |
| The details of the usability part, and whether U-M must review it | The developer |
| Whether this computer already has the local AI models | Check before step 22 |

## What was checked to write this plan

Read in this repository on 2026-12-07:

- the fixture README and the answer key (the row counts above were counted
  from the file);
- which checks are on by default, in
  [Detection pipelines](detection-pipelines.md), and the check names in the
  New scan form's code;
- every option of the scan command of that date (now `axcess scan start`), the
  path settings and request rate in `src/audit/config.py`, and the scan window
  in `src/audit/crawler/js_fetcher.py`;
- the form error check's safety rules, in
  [Form error check](form-error-check.md);
- the rows of the coverage table, and its note on sources.

Not checked. These are from memory or unknown, and the pilot must confirm
them:

- what the free axe DevTools and WAVE extensions can export, and the names
  of their result groups;
- Siteimprove's names for its result groups, whether the account can start a
  crawl on request, and whether its crawler tests a page that has a `noindex`
  tag;
- each vendor's terms of use;
- how long any step takes.

Related: [axe-core on its own compared with the Axcess rule check
(axe)](axe-core-comparison.md), and "Comparing with WAVE by hand" in
[Known issues test page](known-issues-page.md).
