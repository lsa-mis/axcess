# Form error check (WCAG 3.3.1 Error Identification)

Status: built, measured on synthetic pages, and wired into scans behind the
New scan switch "Check that forms describe their errors", **on by default for
public websites** since 2026-11-02 (the developer's decision, after the safety
review below), off by default in sign-in scans (offered there since
2026-11-16; see the policy below), and off in "Scan again with faster
settings". It is not yet validated on real forms by experts. Code:
`src/audit/analyzer/forms/`. Metric: the real-page set, `tests/real_pages/`.
Regression tests: `tests/integration/test_form_error_identification.py`.
Crawl: `tests/integration/test_form_error_crawl.py`.

In a report each failing form is one occurrence, with the submit control as
the control that revealed it ("After clicking"), stored in
`page_a11y_findings` with `pipeline = 'forms'` (migration 0034), WCAG 3.3.1,
Level A, as one of two issues ("How sure" below):

- "Form shows an error without describing it in text"
  (`form-error-identification`), Mostly sure;
- "Form may show an error without describing it in text"
  (`form-error-identification-unclear`), Not sure.

### How sure (the developer's decision, 2026-11-05)

The developer asked for Mostly sure, given no false failure on the real-page
set, with the unclear kinds of page kept Not sure. A failure is unclear when
the press showed any of the four kinds an expert has yet to decide (below,
"Decide the four ambiguous cases"): text already shown with a requirement
word ("Required") that turned an error colour; text a screen reader reads
but the eye cannot see; a field's placeholder that changed; a picture with
alt text (`probe._unclear_signs`, `test_form_error_unclear.py`). Every other
failure is clear: a field marked in error, or a general error message, and no
text that names the field and says what is wrong.

Said to the developer before building it: the real set has 9 failures, so a
false-failure rate of up to 28% (95% upper bound) is not ruled out, and
Mostly sure tells people they can trust a result. The glossary, the report
guide, its diagram and the website now say that Mostly sure covers the form
error check's clear failures as well as rule-engine failures.

Reports made before the split keep their rule (`form-error-not-described`)
and read as they did, all Not sure; a clear occurrence keeps the same
`target_hash`, so its history and reviews carry over, and the comparison of
an old report with a new one treats the two rules as one issue.

## What it does

SC 3.3.1 (Level A): "If an input error is automatically detected, the item
that is in error is identified and the error is described to the user in
text." The check presses each form's submit control once with nothing typed,
watches what the page does, and reports a form that detected an error without
identifying it and describing it in text.

Its priorities, in order: safety, precision, speed, recall.

1. **Safety, decided before any click** (`base.skip_reason`). Never pressed:
   sign-in and account forms (a password field), payment forms (card fields),
   forms with a CAPTCHA, search forms, sensitive actions (Delete, Pay, Donate,
   Unsubscribe, Sign out, and the rest of `SENSITIVE_WORDS`), forms with
   nothing empty, and forms with no submit control. Every other form is
   pressed inside Click-Through's network guard, which blocks every request
   that could change anything and every page navigation. The check never
   types, clears a value or presses Enter.
2. **Precision** (`base.classify`). "Fail" needs a field newly marked
   `aria-invalid="true"`, turned an error colour (red or orange) or given an
   error class, and no new visible text, in words, describing it. Text counts
   as a description when it is linked to the field (`aria-describedby`,
   `aria-errormessage`), beside the field with error wording or a marked
   field, or announced or in an error colour with error wording. A form that
   shows nothing is not a failure. A form that tried to send itself is "not
   checked", never pass or fail, because the server's answer is unknown.
3. **Speed.** One attempt per form, at most 5 per page, a form repeated across
   pages checked once per scan, about 1.4 s per form.

Outcomes: `fail`, `pass`, `native` (only the browser's own message),
`not_applicable`, `not_checked`, `skipped`.

## Measured results

The metric is the labelled real-page set (`tests/real_pages/`, `make
real-pages`; DETECTION_EFFICACY.md). 2026-11-05, full scans with the
public-website defaults: 37 scored forms on 22 pages, all 9 failing forms
failed and none of the 28 others did; 2 more are disputed. Most of these
pages were used to tune the check, so it is not independent, and with 9
failures the false-discovery rate could be as high as 28% (95% upper
bound).

### Pages we wrote (regression tests, not the metric)

| Batch | Scored | Precision | Recall | Honest? |
| --- | --- | --- | --- | --- |
| Independent (written without seeing the detector), before any change | 24 | 100% (8/8) | 80% (8/10) | **Yes** |
| Blind 1, before the fixes it led to | 14 | 75% | 60% | Was; now tuned against |
| Blind 2, before the fixes it led to | 14 | 83% | 83% | Was; now tuned against |
| Real pages: copies of the first real-page mistakes, before the fix | 4 | 25% (1 of 4 failures right) | 100% (1/1) | No: written to the bug |
| All 142 scored cases, current code (2026-11-05) | 142 | 100% (0 false positives) | 96.2% | Mostly tuned against |

No form that must be skipped has ever been pressed. These are regression
evidence on synthetic pages, not a real-world accuracy estimate
(`DETECTION_EFFICACY.md`).

## Real pages (2026-11-03)

Run by hand in a visible browser on 32 public pages (validation-library
demos, design-system docs, accessibility demos), one fresh browser context
per page as in a scan. Each verdict was checked against the before/after
screenshots by the developer's agent, not by an accessibility expert, so
this is a sanity check, not validation. Pages behind a Cloudflare check
were left out.

| Run | Fail | Pass | Browser's own message | Wrong verdicts |
| --- | --- | --- | --- | --- |
| First, 14 pages, code before the fixes below | 3 | 0 | 0 | All 3 fails (Bootstrap, Parsley) |
| 32 pages, after the fixes below | 0 | 25 | 4 | None found |
| 54 pages (the 32, broken-on-purpose practice sites, Accessible University) | 2 | 28 | 5 | None found |
| The same 54, after the group fix below (report #41) | 3 | 28 | 5 | None found |
| 12 pages that an outside source says fail 3.3.1, and 2 of their fixed versions | 4 | 2 | 0 | None found |

The first run's mistakes, and one found later on atlassian.design, each
became a "real pages" case (`r01` to `r04` in `form_error_cases.py`) that
fails on the old code:

- Text the page revealed (Bootstrap's hidden feedback) was thrown away
  when the same words were visible elsewhere on the page.
- A radio group's single message (Parsley) was judged per radio button.
- Hint text in other forms' live regions, past a 6000-element cap on the
  record of visible text, counted as this form's error message.

The same runs found three robustness bugs, each with its own test: form
locators that matched several forms (`path` now climbs until unique), a
change watcher that kept busy pages' main thread occupied past the 30 s
limit (`test_form_error_busy_page.py`), and a network guard that could be
left on, or hang, when that limit cancelled it
(`test_exploration_guard_cleanup.py`).

The two true failures are both Accessible University "before" pages
(washington.edu and its updated copy on openassessittoolkit.github.io):
a box inside the form says "Your form has errors. Please correct them and
resubmit." It names no field, and no field is marked. The check counts error
words alone only for text inside the form itself, and only strong ones
(error, invalid, incorrect, failed, problem, could not be sent), since hint
and thank-you text use the weak ones; `r05` copies the page and `r06` is
the decoy. Its fixed "after" page comes out as the browser's own message.

The rerun's new failure is Foundation's Abide radio and checkbox example
(get.foundation/sites/docs/abide.html): pressed, its labels turn red with
no text (seen in the screenshots; no outside source, as it is a library's
documentation). It is unstable: on the earlier run the page tried to send
the form, which made it "not checked".

### Pages an outside source says fail (2026-11-04)

Found by searching for demos whose own documentation, answer key or test
case says the form fails 3.3.1; each returned HTTP 200 with no Cloudflare
or CAPTCHA check. Run in a visible browser, each failure checked against
its screenshots.

| Page | Source says | Check | Right? |
| --- | --- | --- | --- |
| Section 508 Baseline `TF10/10.D-2-fail-2.html` | colour only, fail | fail | Yes |
| Section 508 Baseline `TF10/10.D-2-fail-3.html` | generic "Error.", fail | fail | Yes |
| Audit training lab, Fernhill `?defects=V14` | red borders only | fail | Yes |
| Fernhill `?defects=none` (fixed) | passes | pass | Yes |
| mackjudd.com `contact.html` (a scanner's test fixture) | red borders only | fail | Yes |
| Section 508 Baseline `TF10/10.D-2-fail-1.html` | fails: message not announced | pass | Yes for this check: the visible text describes the error; announcing it is not judged |
| W3C conformance-model museum, checkout payment | border colour only | skipped | By design: a payment form |
| Audit training lab, Cedar Valley `?defects=F05` and `none` | legend turns red only | skipped | By design: a password field |
| Accessible Web Project test suite, understandable | "Something went wrong" | its failing form skipped | By design: a password field |
| GOV.UK tool audit, two "errors" test pages | colour only / not identified | skipped | Nothing to press: the error state is fixed in the page |

Second search, 2026-11-05, run as full scans with a real scan's settings
(the other checks first), each verdict checked against its screenshots:

| Page | Source says | Check | Right? |
| --- | --- | --- | --- |
| a11y-fails (karstenlenz.github.io) `wcag-exercises/3_3_input_assistance.html` | "intentionally bad accessibility" (weak: no text names this failure) | fail: the Name field turns red, no text | Yes, by the screenshot |
| RSD Ingeniería `entrega-1/contacto.html` (a course project's error map: C3, C6) | colour only, 3.3.1 | skipped: no submit control | Missed: its "submit" is a `<div onclick>` |
| RSD Ingeniería `entrega-2/contacto.html` (fixed) | passes | pass | Yes |
| Discover Saturn `property-detail.html` and `index.html` (a scanner's practice site) | colour only and not linked to the field, 1.4.1 / 3.3.1 | pass | Disagrees: red text ("Required", "Enter a valid email") shows under each field; not linking it is a screen-reader problem this check does not judge |
| Discover Venus `forms/demo-4-errors.html` | fails | skipped | Nothing to press: a static mock |
| Section 508 Baseline `TF10/10.D-all-pass-1/2/3.html` | passes | no form found | Not judged: no `<form>`, and "Validate Number" is not a submit-like name |

W3C's BAD "before" survey also fails now, but only in a scan that sends
empty forms, and was confirmed only on the survey's own code run offline
(the section below), not on w3.org.

What the real pages show the check cannot do yet: seven failures are
still too few to measure recall on real forms. Most forms on library demo pages are
skipped (sign-in, search, no submit control, nothing empty), and 12 were
"not checked" because the page sent the form to its server when pressed.
W3C's BAD "before" survey is one of those: it is checked only on the
server, so the check cannot see its red questions without sending the form.

## Sending empty forms (opt-in, 2026-11-04)

The developer's decision, after W3C's BAD "before" survey came out "not
checked": it is checked only on its server, so its red questions appear
only in the page the server sends back. New scan's form question has a third
answer, **Check forms, and send empty ones to this site**
(`send_empty_forms`, stored as `form_send_empty_forms`). It is never a
default, and off in "Scan again with faster settings". Since 2026-11-16 a
sign-in scan offers it too, where the site receives each empty form from
the signed-in account; New scan says so beside the choice.

A form is sent only when all of these hold (`ErrorIdentificationProbe._may_send`):
the skip rules already passed (sign-in, payment, CAPTCHA, search, delete);
it is a real `<form>` in the page itself, not in a frame; every field a
person can see is empty, nothing ticked or chosen (hidden values such as
tokens still go with it); it goes to the same site, by GET or POST, in the
same window; and fewer than 25 forms were sent in this scan.

The network guard (`interaction.safety.Submission`) then lets exactly one
request through: that form's own submission, a top-level navigation to its
action. A script that sends the form some other way is still blocked, which
still means "not checked". Once the submission is through, the reply page
may read from the same site (GET and HEAD: its styles and scripts), so it
is judged as the site shows it; every write, every other navigation and
every other site stay blocked. The socket hold covers the page before the
press, not the reply page, which loads like any page the crawler opens.
The check finds the form again on the reply page by its fields and submit
control, and compares it with the record from before the press. A reply
page without the form is "no sign of an error" (the site accepted it, or
went elsewhere).

First real scan (report #39, the BAD survey, 2026-11-04): "could not
judge". Click-Through runs first on the same page. It ticked all eight of
the survey's radio buttons, and it puts a page back only when a click
leaves it. So the form check found answers ticked, rightly refused to send
the form, and the guard blocked its submission. The same leftover state
also changed what the check pressed in scans that do not send. The fix:
before its first press, the check reloads the page when any field differs
from what the page's markup set (`changed` in `_COLLECT_JS`), and plans
again. `test_buttons_ticked_by_click_through_are_cleared_before_sending`
runs the real Click-Through first and fails without the fix.

Second real scan (report #41): sent, and judged "no sign of an error",
a miss. What the reply shows, from the survey's PHP in W3C's `bad.zip`:
for an unanswered question the server wraps its heading in `<font
color="red">`, in a row above the answers, and explains nothing; the
newsletter messages appear only when something was typed there. W3C's
Easy Checks page says the same ("errors are only indicated by the label
being red, and there is no explanation of the errors"); its evaluation
report passes 3.3.1 as "no corresponding content", which does not match
the page's behaviour. The heading is inside the question's group, but the
check read only the group's first 12 elements, and nested layout tables
put it past the 16th. It now reads 200.
`test_the_bad_survey_reply_fails` holds a cut-down copy and fails on the
old code; the survey's own code, rendered offline, fails now.

Third round of real scans (reports #44 to #52, 2026-11-04): the two
Section 508 pages that fail alone passed through a scan with "no sign of
an error". The keyboard and focus checks run first and move focus through
every field; those pages check a field when it loses focus, so it was
already red before the press. A field's value does not show that, so the
check now reloads the page before its first press whenever it will press
a form (`test_form_error_after_other_checks.py`, which runs the real
keyboard check first). A full scan with the reports' own settings then
gave the right answer on 15 real pages, the seven failures included.
The survey (report #46) was sent but nothing was stored, and its own code
run offline fails with the same settings, so the live reply must differ
(a Cloudflare check on the POST is likely; not seen). Each form's result
is now logged (`forms.result`, with the reply's status and title) so the
next scan says which.

Why it is opt-in: an empty form is not harmless. It still sends hidden and
preset values, and many sites act on any submission, emailing a blank
contact message to a person or creating a record. It is for sites the
person owns or test sites. Tests:
`tests/integration/test_form_error_send_empty.py`.

## To do

Ordered by what blocks using the check, then by expected value.

### 1. Before it runs in scans

- [ ] Validate on real forms: a sample of U-M public sites, labelled by at
      least two accessibility experts with disagreements settled, held out
      from tuning, with confidence intervals. Its clear failures became
      Mostly sure before this, by the developer's decision (2026-11-05);
      validation says whether that holds. Who: the developer's team will
      label the forms (decided 2026-11-05).
- [ ] Decide the four ambiguous cases with an expert (all reported as
      `fail`, Not sure, "Form may show an error without describing it in
      text", since 2026-11-05): a "Required" hint that only turns red; a
      message only screen readers get; a placeholder that changes to
      "Required"; a message drawn as an image with alt text.
- [x] Decide the policy for sign-in scans (2026-11-02): never. New scan had
      no switch for it there, and the fetcher refused it in a signed-in
      browser. Pressing submit while signed in could act as the person, even
      with every request blocked.
- [x] Changed (2026-11-16, the developer's decision): the sign-in form offers
      every setting the public form does, the form error check included, as
      an explicit opt-in, off by default. Its hints say that each form is
      pressed, or sent, as the person signed in. Its log lines in a sign-in
      scan leave out the page address, the form's text and the reply's title
      (`ErrorIdentificationProbe.private`).
- [x] Safety review of what the guard cannot block (2026-11-02). Found: it
      let same-origin GET, HEAD and OPTIONS requests through, and it cannot
      see sockets, so a socket open before the press could send, and a new
      one could open. Closed for this check: the guard's strict mode blocks
      every request of the page while a form is pressed, reads included, and
      the probe holds WebSocket and RTCDataChannel sends, and new
      WebSockets, in every frame (`_HOLD_JS`). A send held or a write refused
      leaves the form "not checked". Proved by
      `tests/integration/test_form_error_guard.py`, which fails without the
      fix. Left open, and said in the code: a page that kept its own copy of
      a socket's `send` before the press, and channels the browser offers
      beyond those (WebTransport). Service workers were already blocked.

### 2. Wiring it into Axcess

- [x] Run it in the crawl (`crawler/js_fetcher.py`), last on each page,
      behind a scan setting (off by default), with its own time budget.
- [x] Store results in `page_a11y_findings` with its own pipeline and rule
      id, the fields in error and the messages seen.
- [x] Report it: the check name "Form error check" in `lib/terms.ts`, an
      ordinary Issues row (Mostly sure when clear, Not sure when unclear,
      since 2026-11-05), a guidance card for 3.3.1 (now in
      `analyzer/forms/report.yaml`).
- [x] Screenshots before and after the press, for the occurrence: the form,
      outlined, in the page itself (not in a frame), when the scan keeps
      screenshots. The after picture is the finding's `screenshot_hash`, the
      before one `before_screenshot_hash` (migration 0035); the issue's
      screenshots page shows the pair, "Before" above "After".
- [x] A "What was checked" row with its pages, pressed, skipped and not
      checked counts (scan counters, migration 0036; older scans say
      coverage was not recorded).
- [x] The glossary ("Form error check", "Error identification") and
      `docs/reading-your-report.md` (its screenshots and its "What was
      checked" counts).
- [ ] Move 3.3.1 in `src/audit/rules/wcag_coverage.yaml` from `manual` to
      partly automated, and update `docs/coverage-tracker.md` ("Form errors
      and stateful criteria") and the public coverage page.
- [x] Add the layer to `DETECTION_EFFICACY.md` ("Form error check") and the
      detection-evals workflow (job `form-error-check`, with Chromium). The
      measurement now also gates recall at 80%, as every other layer is.

### 3. Recall gaps (known misses)

- [x] A generic banner placed right after the last field ("A required field
      is missing.", independent case i07) was tied to that field by position
      and counted as identifying it (2026-11-05). Text tied only by position,
      in a form with several fields, that speaks of fields in general ("a
      required field", "all fields") is no longer tied; "This field is
      required." still is (decoy d13).
- [x] Fields inside web components' shadow DOM (2026-11-05). The check
      now looks inside open shadow roots for fields, their groups, their
      messages and the changes the press makes, and hears the browser's own
      message on each field, since the "invalid" event does not leave a
      shadow root. A page with no shadow root keeps the native lookups.
      Case `f21` now fails; decoys `d14` (the component writes its own
      error text, passes) and `d15` (an unchanging red asterisk) hold. On
      shoelace.style's form-controls page, with its announcement dialog
      closed, 5 forms are now judged where none was: 3 "browser's own
      message", 1 no sign of an error, and 1 fail, the custom-validation-
      styles example, whose hint text only turns red for Name (the first
      ambiguous case above: disputed until an expert decides). Lion,
      Spectrum Web Components and Material Web's pages still have no form
      to judge (no `<form>` or no submit control). In a real scan Shoelace's
      dialog covers the page, so its forms are counted "could not be
      pressed" (below).
- [ ] Only the submit button reacts (turns red, shakes): deliberately not
      reported, for precision. Revisit only with real-world evidence.
- [ ] Forms submitted only with Enter: the check never presses Enter, a
      safety rule. Changing it is the developer's decision.
- [x] The 2 disputed real pages (Section 508 TF10 10.D-2 fail-1, Discover
      Saturn): their visible text describes the error, so the check
      passes them for 3.3.1. What they do lack (the message is not
      announced, SC 4.1.3; it is not linked to its field, SC 1.3.1) is
      out of this check's scope. The developer's decision (2026-11-05):
      leave them disputed and unscored, with no separate check for now.
- [x] Multi-step forms: only the first step is checked, and the report says
      so ("What was checked", the coverage page, the glossary).
- [x] A form whose press fails (a dialog covers the page, the click times
      out) was dropped from the scan's counts. It is now counted as
      skipped, "the submit control could not be pressed" (2026-11-05).
- [x] After a reload the check planned at once, so a form a script builds
      after "load" (Shoelace's appear 0.27 s later) was not found and the
      page was not judged. It now waits up to 3 s for the forms it planned
      to come back (2026-11-05; `test_form_error_after_other_checks.py`).
- [x] A submit control that is not a button (2026-11-05): RSD Ingeniería's
      "before" contact form submits from a `<div onclick>`. A form with no
      button now takes the one clickable element with text after its last
      field (`r07`); two such elements, or one above the fields, are not
      pressed (decoys `r08`, `r09`).
- [x] A group of fields with no `<form>` is pressed only when its button's
      name is submit-like (`SUBMITISH`); "Validate Number" (Section 508's
      pass pages) was not, so those pages were never judged. "validate" is
      now one (2026-11-05; `r10` passes, `r11` fails).
- [x] Server-side validation, where the error appears only after the request:
      possible only by letting an empty request through, so an explicit
      per-scan opt-in, never by default. Done as "Check forms, and send
      empty ones to this site" (2026-11-04; "Sending empty forms" above).

### 4. Speed

- [x] Wait until the page goes quiet instead of a fixed 1.2 s: measured on
      the real-page set (2026-11-05) and not built. On most forms the last
      change came 50 to 350 ms after the press, so a quiet rule could save
      about 0.5 to 0.7 s a form. But PrimeVue's forms changed text at 530 ms
      and again at 1,201 ms, and mackjudd.com at 972 ms (its countdown). A
      rule that stops at the first quiet moment can stop before a late
      message, and then the marks without their text read as a failure: a
      false failure, and precision comes before speed. Click-Through tried
      both faster designs and kept a fixed wait for the same reason
      (`InteractionProbe.settle_ms`). Revisit only with a way to tell a
      finished page from a pending timer.
- [x] Measure the cost of reloading the page (2026-11-05). The check now
      reloads before its first press too. A reload of six real pages with
      forms (Atlassian, Mantine, shadcn, PrimeVue, Bootstrap, RSD) took
      0.0 to 1.9 s, warm: once per page with a form to press, against the
      check's 30 s budget per page.
