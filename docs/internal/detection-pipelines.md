# Detection pipelines

This page is for people who build and maintain Axcess. It lists every
detection pipeline, shows how each result is assigned to a report group, and
describes the safeguards that keep uncertain results out of the Mostly sure group.
When you are ready to add or tune a check, continue with
[Adding or tuning a check](adding-a-check.md).

Report groups and other terms are defined in the [glossary](../glossary.md).
Code references name the file and function rather than line numbers, because
line numbers drift.

## Pipelines at a glance

A pipeline is one source of [findings](../glossary.md#finding). Most
pipelines write rows to the `page_a11y_findings` table and tag each row with a
`pipeline` value. Image-of-text results and linked documents live in their own
tables.

| Pipeline | What it detects | WCAG criteria | Source module | Stored `pipeline` value | Report group (code lane value) | Key limits |
| --- | --- | --- | --- | --- | --- | --- |
| [axe-core](../glossary.md#axe-core) | Rule violations in the rendered page: missing names, alt text, and labels, ARIA misuse, contrast, language, landmarks, [target size](../glossary.md#target-size) (WCAG 2.2 scans), and more. | A and AA rules at the default level (or A only, or AAA, when chosen), of WCAG 2.1 by default or 2.2 when chosen, plus best-practice rules with no criterion (shown as BP). | `src/audit/analyzer/axe.py`, running the committed bundle `src/audit/web/static/axe.min.js` (axe-core 4.10.2). | `axe`, with `engine_outcome` set to `failed`, or to `cant_tell` for a result axe could not decide. | `failed`: Mostly sure (`likely_barrier`), including best-practice rules. `cant_tell`: Not sure (`expert_review`). | Scans made before 2026-11-10 dropped the results axe could not decide (its `incomplete` results). The check at load also reads every visible frame in the page, other sites' frames included (`AxeAnalyzer.run` with `frames`), and names each element by its frame first (`#tool > .button`); a frame that could not be read is a `frame-tested` result. Experimental and deprecated rules never run, so `label-content-name-mismatch` (2.5.3) is never checked. HTML snippets are capped at 4,000 characters. |
| [Siteimprove Alfa](../glossary.md#siteimprove-alfa) | Failed and "cannot tell" outcomes from Alfa's [ACT rules](../glossary.md#act-rule), on a snapshot of the crawler's own tab: at load, right after axe, and in each page state Click-Through or site search opens (only what a state added is kept, with the control that revealed it, and the state's page code is saved for the Inspector: taken tentatively while the state is open, kept only if Alfa found something new there). | Per ACT rule, at the level chosen for axe. | `src/audit/analyzer/alfa.py`, `alfa_worker.py` and `alfa_states.py`, and the Node runner in `src/audit/alfa_runner/`. | `alfa`, with `engine_outcome` set to `failed` or `cant_tell`. | `failed`: Mostly sure (`likely_barrier`). `cantTell`: Not sure (`expert_review`). | Needs `make alfa-install` and Node 22 or later. One Node process per crawler worker (`worker.mjs`) checks the snapshots, 75 seconds per snapshot; snapshots up to 8 MB, at most 24 waiting. A page read without the browser is not checked, the same as axe. Scans made before 2026-11-23 used Alfa's own browser, at page load only (`alfa_capture` in the scan's settings). At most 200 findings per page, failures first. `passed` and `inapplicable` outcomes are counted, not stored. |
| Page code | Problems in the page code that axe does not look for: a field named only by its placeholder, a label tied to no field, a `title` that repeats the text it is on, and text that may look like a heading but is not marked as one. | 3.3.2 (A) `markup-placeholder-only`; 1.3.1 (A) `markup-label-for-missing` and `markup-styled-as-heading`; none (BP) `markup-title-repeats-text`. | `src/audit/analyzer/markup/`. | `markup` | Placeholder and label rules: Mostly sure (`likely_barrier`). Heading guess: Not sure (`expert_review`), with low confidence. Repeated title: For information (`informational`). | Reads the page as it loaded and changes nothing. Up to 50 results per rule and page, 20 for the heading guess. |
| Keyboard | A [keyboard trap](../glossary.md#keyboard-trap): focus that stays on one element through repeated Tab and Shift+Tab presses. | 2.1.2 (A), rule `keyboard-trap-stuck`. | `src/audit/analyzer/keyboard/` | `keyboard` | Measured (`measured`). Rows from older probe versions: For information (`informational`). | Up to `max_focusable * 2 + 4` Tab presses (104 at the default of 50). Flags an element only when 4 Tabs and then 4 Shift+Tabs all stay on it. Stops at the first trap, so at most one finding per page. Does not test focus order, focus visibility, or reachability. |
| Focus | A focused control completely hidden behind a solid sticky or fixed header or overlay ([focus not obscured](../glossary.md#focus-not-obscured)), and elements with a positive `tabindex`. | 2.4.11 (AA) `focus-not-obscured`; 2.4.3 (A) `focus-order-positive-tabindex`. | `src/audit/analyzer/focus/` | `focus` | `focus-not-obscured`: Not sure (`expert_review`). Positive `tabindex`: Measured (`measured`). | Moves focus through the first 150 focusable elements, forward and then backward, as Tab and Shift+Tab would, within 15 seconds. Reports an element only when every point sampled on it is covered; a partly covered element or a see-through bar is not reported. Tests the first 150 `[tabindex]` elements. No model. |
| Form errors | A form that, when submitted empty, marks fields in error (`aria-invalid`, a red or orange colour, or an error class) without saying in words which field is wrong and what is wrong. | 3.3.1 (A) `form-error-identification` (clear), `form-error-identification-unclear` (one of the four undecided kinds); `form-error-not-described` in reports made before 2026-11-05. | `src/audit/analyzer/forms/` | `forms`, with `revealed_by` set to the submit control's name. | Clear: Mostly sure (`likely_barrier`). Unclear, and every row in older reports: Not sure (`expert_review`). | On by default in public scans and off in sign-in scans. Presses each form's submit control once, with nothing typed, inside the network guard; at most 5 forms per page, a repeated form once per scan, about 1.4 s per form. Never presses sign-in, payment, CAPTCHA, search or sensitive-action forms, or forms with nothing empty. A form that tries to send itself is "not checked", unless the scan may send empty forms (`send_empty_forms`). See [Form error check](form-error-check.md). |
| Responsive | Sideways scrolling at 320 CSS px ([reflow](../glossary.md#reflow)), text cut off at about 200% zoom ([resize text](../glossary.md#resize-text)), and text cut off with wider spacing ([text spacing](../glossary.md#text-spacing)). | 1.4.10 (AA) `responsive-reflow-overflow`; 1.4.4 (AA) `responsive-text-clipped`; 1.4.12 (AA) `responsive-text-spacing-clipped`. | `src/audit/analyzer/responsive/` | `responsive` | Reflow: Measured (`measured`). Cut-off text: Not sure (`expert_review`). | Reflow at 320 x 900 with an 8 px tolerance; zoom uses a 640 x 450 viewport as a stand-in for 200%. Clipping means more than 4 px hidden by `overflow: hidden`, skipping `text-overflow: ellipsis`, in text that is not cut off without the zoom or the spacing. Up to 5 offenders per check and 2,000 elements scanned. Runs on a freshly loaded page after Click-Through, because it resizes the viewport. |
| Visual | Audio that plays by itself with no control, video that plays by itself with no [pause button](../glossary.md#motion-check), `<marquee>`, and a visual reading order that differs from the DOM order. | 1.4.2 (A) `visual-autoplay-audio-no-control`; 2.2.2 (A) `visual-motion-no-pause`; both again with `-unclear` at the end, where something on the page may be the control, or where a check may have started the media; 1.3.2 (A) `visual-meaningful-sequence`. | `src/audit/analyzer/visual/` | `visual` | Audio and video measured playing: Measured (`measured`), or Not sure (`expert_review`) for the `-unclear` rules. Reading order: Not sure. Motion with no measurement (a `<marquee>`, and rows from older versions): For information (`informational`). | Measures 350 ms of playback instead of trusting `autoplay` markup; audio must last over 3 seconds, and video over 5 or repeat (`loop`). A video that does not show is not judged: one on a slide beside the one that shows, or in a closed panel. The check waits up to 1.75 seconds while a slide moves. Media starts by itself when it has `autoplay`, or when it already plays before the first check that presses Tab or scrolls (`what_plays`), so a script's `play()` counts too. Media first found playing after that is Not sure when the page shows it as it opens, and left out further down, where scrolling to it is what started it. A pause button counts when its name says pause or stop, it can be seen, Tab reaches it, and it points to the media or lies on it or within 64 px of it (`pause_control.py`). It is never pressed. Looks from the top of the page, then puts it back: Chromium stops a silent video that is out of view, and the keyboard check, which runs first, leaves the page scrolled down. Not looked at: a video below the first 900 px that starts only once in view, as a silent `autoplay` one does, and media inside a web component (shadow DOM) or a frame. Reading order needs a reachable vision model: one screenshot and one call per page, up to 60 text blocks, at most one finding per page. No flashing (2.3.1) check exists. |
| Interaction (Click-Through) | Problems that appear only after a control is used, such as an open menu, dialog, tab, or disclosure (a [page state](../glossary.md#page-state)). | Whatever the rule maps to. | `src/audit/analyzer/interaction/` | `axe` or `alfa`, with `revealed_by` set to the operated control's name. | The same as at page load: `failed` is Mostly sure (`likely_barrier`), `cant_tell` is Not sure (`expert_review`). | Needs a rule check tool: axe, Alfa, or both. The other checks run in revealed states as well (below), and problems already present at load are not reported again. Up to 100 clicks, 20 per repeated control shape, 5 levels deep, and 120 seconds per page. A re-run reads the page's frames only when the click brought in a new one. Presses a link only when its address names no page (none, `#`, or `javascript:`). Skips controls with destructive names and blocks navigation, non-GET/HEAD/OPTIONS requests, and cross-origin requests. With `interaction_sends` (New scan's "Let the buttons it presses send anything", off by default), none of the page's own requests are blocked, whatever their method or site. A press may load a page on the sites the scan covers with a POST; its address joins the crawl queue. A page the press opens in the tab that way, or draws in the same document (only the part of the address after `#` changes), is also gone through there, frames first, each address once (`_explore_view`); its findings and states belong to the page the sweep started on. The clicks, time and kept states per page are then 5 times larger (`SENDS_LIMITS`), and `_SEND_BLOCKED_WORDS` are refused too (`safety.Sends`). |
| Configured search journeys | Problems on search results pages that exist only after a query is entered. | Whatever the rule maps to. | `src/audit/crawler/search.py` | `axe` or `alfa`, with `revealed_by` set to `Configured search`. | The same as at page load. | Runs only when the scan carries a confirmed search configuration (1 to 6 fields). Defaults to 3 result pages (at most 5) and 20 results (at most 50), within 120 seconds. Needs a rule check tool and browser rendering. Keeps axe's failures only, not the results axe could not decide. |
| [Image of text](../glossary.md#image-of-text): [OCR](../glossary.md#ocr), optional vision model, inline SVG text | Words inside images, how the alt text compares with them, and text drawn inside inline `<svg>`. | 1.4.5 (AA) for `essential` images; 1.1.1 (A) for the other classes. Adequate and unclassified groups get no criterion. | `src/audit/extractor/` (including `svg_text.py`), `src/audit/analyzer/ocr/`, `src/audit/analyzer/vlm/`, `src/audit/synthesizer/` | None. Rows live in `images`, `page_images`, `analyses`, and `findings`; issue rows use `image`. | Adequate alt: For information (`informational`). Otherwise Not sure (`expert_review`), with low confidence when unclassified. | Reads `<img>` and `<picture><source>` only (not CSS backgrounds or `<canvas>`), up to 25 MB per image. An OCR text candidate needs mean word confidence of at least 60 and at least 3 words; SVG and icon files are not OCR'd, and inline SVG text is flagged with no OCR or model. The vision model sees OCR candidates only, and alt adequacy is a string comparison, not a model. Synthesis writes the findings when the scan ends, however it ends, if it saved a page. |
| Semantic analyzers | Wording that rule engines cannot judge: audio with no transcript, vague link text, vague headings, and missing or vague form labels. | 1.2.1 (A), 2.4.4 (A), 2.4.6 (AA), 3.3.2 (A); rule id `semantic:<sc>`. | `src/audit/analyzer/semantic/` | `semantic` | Not sure (`expert_review`). | Reads the page HTML, so rows have no screenshots; per page it sends at most 40 audio elements, 50 links, 60 headings, and 50 form fields, and drops the rest with only a log line. The whole pass is skipped unless its model is ready: the one the desktop app's AI setup chose, or the text default model (`gemma2:9b`) in Ollama. Only 4 of the 11 default criteria have an analyzer. 2.4.4 drops low-confidence flags; the others keep them as `minor`. |
| Protected image leads | Text in images on protected-scan pages, found in memory by the protected-scan companion. | Stored as 1.4.5 (AA). | `src/audit/protected/companion.py` | `protected_image` | Not sure (`expert_review`). | Protected scans only (see [Protected scans](protected-scans.md)). Image bytes and OCR text are not retained. |
| [Document check](../glossary.md#document-check) | Facts about the PDF, Word and PowerPoint files and the Google Docs and Slides that pages link to, such as missing tags, title, or language. | None stored. The PDF checks follow WCAG techniques such as PDF16 and PDF18 (`pdf_check.py`). | `src/audit/linked_files/` | None. Rows live in `linked_files` and `linked_file_refs` and show on the Documents tab, not in the Issues table. | None: each file has its own result. | Downloads at most 200 files per scan unless changed, up to 10 MB each, and lists the rest without checking them. See [The document check](document-check.md). |

A few rules apply across the table:

- Every browser check needs a [rendered page](../glossary.md#rendered-page).
  A Fast scan (`static_only`) opens in the browser only the pages that need
  scripts, so its other pages get no browser check, axe and Alfa included.
- Inside one browser fetch the order is fixed (the browser checks' own order, and
  the reasons, are in `src/audit/analyzer/page_checks.py`): axe, Alfa's snapshot, page
  code, keyboard, focus, visual, interaction, then responsive (on the page
  loaded again, if Click-Through changed it), then element screenshots, then
  the search journey, then the form error check, which presses submit and
  reloads the page, then the opened page states again (`JsFetcher._visit` in
  `src/audit/crawler/js_fetcher.py`).
- In a page state that a click opens, axe and Alfa read the whole page. The
  other checks judge only the part the click opened, and each runs only where
  it could find something: the motion check where there is a video or sound,
  keyboard and focus where Tab can stop, and so on
  (`src/audit/analyzer/revealed.py`). Page code and motion run while
  Click-Through has the state open. Focus, keyboard, responsive and form errors
  use the page, so they run last, in the state opened again on a freshly loaded
  page (`src/audit/analyzer/state_checks.py`). On one page that is at most 10
  states, 3 of them built alike, and 90 seconds; past that, the page's
  Click-Through row says that only some states were checked. It says so too when
  a state does not open again. With `interaction_sends`, a state is still opened
  again without sending the site anything, so one that needs the site's answer
  stays closed, and a page that a press opened in the tab gets the page code and
  motion checks only.
- Not in page states: the semantic checks, the image checks and the visual
  reading order, which need an AI model, and anything inside a frame. A search
  result gets axe and Alfa alone.
- Image classifications come from the vision model prompt
  (`src/audit/analyzer/vlm/prompts/classify_v1.txt`). There, `essential` means
  text that carries unique information and should usually become real text.
  It is not the "essential" exception in WCAG 1.4.5.

### Default state per entry point

Every way to start a scan offers the same checks and reads one set of
defaults: a browser check's own `check.json`
(`src/audit/analyzer/<key>/`), and `src/audit/rules/scan_defaults.json` for the
rest:

- **Public scan:** the New scan form, `axcess scan start` and
  `POST /api/scans`.
- **Sign-in scan:** the form's sign-in tab, `axcess sign-in open` and
  `POST /api/local-login-scans`. Its defaults differ only where a check's
  `default_signed_in` or the file's `sign_in` part says so.

Every on/off option has a `--no-` form, such as `--no-focus-check`. A `skip_`
field turns its check off when it is true.

| Check | Label on the New scan form | `axcess` option | API field | Public scan | Sign-in scan |
| --- | --- | --- | --- | --- | --- |
| axe-core | "Rule check tool": "axe" or "Both" | `--rule-check` | `scan_engine` | On | On |
| Siteimprove Alfa | "Rule check tool": "Alfa" or "Both" | `--rule-check` | `scan_engine` | Off | Off |
| Page code | "Check the page code for problems the rule check misses" | `--page-code-check` | `skip_markup` | On | On |
| Keyboard | "Check for keyboard traps" | `--keyboard-check` | `skip_keyboard` | On | On |
| Focus | "Check that keyboard focus is never hidden" | `--focus-check` | `skip_focus` | On | On |
| Form errors | "Check that forms describe their errors" | `--form-check`, `--send-empty-forms` | `skip_forms`, `send_empty_forms` | On, with no form sent | Off |
| Responsive | "Check narrow screens and zoom" | `--zoom-check` | `skip_responsive` | On | On |
| Visual | "Check motion and animation" | `--motion-check` | `skip_visual` | Off | Off |
| Interaction | "Open menus, tabs, and pop-up windows (Click-Through)" | `--click-through`, `--let-buttons-send` | `skip_interaction`, `let_buttons_send` | On, with nothing sent | On, with nothing sent |
| Configured search journeys | "Use a search box to find more pages" | `--search-for` and the other `--search-` options | `search` | Off | Off |
| Image of text: OCR | "Read text inside images (OCR)" | `--image-text-check` | `skip_ocr` | On | Off |
| Image of text: inline SVG text | None | None | None | On, with or without OCR | Off, unless OCR is on |
| Image of text: vision model | "Compare image text with alt text (vision model)" | `--ai-image-check` | `skip_vlm` | Off | Off |
| Semantic analyzers | "AI review of wording" | `--ai-review` | `skip_semantic` | Off | Off |
| Document check | "Check the documents the pages link to" | `--document-check` | `skip_documents` | On | On |
| Protected image leads | None | None | None | Not produced | Not produced; protected scans only |

Things that surprise people:

- A field left out of an API request gets the default. That includes
  `skip_forms`: a public scan started without it runs the form error check,
  which presses submit buttons.
- Fast scan (`static_only`, `--fast`) turns Click-Through off, and site search
  cannot run with it.
- Click-Through and site search run with axe, with Alfa, or with both.
- The visual check's reading order also needs the vision model.
- In a sign-in scan the vision model needs OCR, and both need the person's
  agreement to save images from signed-in pages on this computer
  (`image_analysis_acknowledged`; choosing `--image-text-check` gives it).
- With AI features off in the desktop app, the vision model and the AI review
  never run, whatever the request says.
- "Scan again with faster settings" is the public defaults with Click-Through
  and the form error check off.
- Protected scans do not read this file. They have their own settings, in
  `src/audit/web/protected_api.py`.

## How a check is assigned to a report group

![Diagram of the four report groups in the How sure column. Mostly sure holds rule failures from axe-core and Siteimprove Alfa, including axe-core failures found after clicking or after a configured search, clear form errors, where a field is marked in error with no text that says what is wrong, fields named only by their placeholder text, and labels tied to no field; confirm them on the page, fix, and rescan. Measured holds what the browser measured with no AI: keyboard traps, sideways scrolling at phone width (reflow), a changed Tab order, and video, moving text, and sound with no way to stop them; check it on the page before you report it. Not sure holds text cut off when zoomed or spaced out, focus hidden behind a bar, form errors and pause buttons that are unclear, text in images whose alt text is missing or does not match, text that looks like a heading, AI checks, and axe-core and Alfa "cannot tell" results; a person tests and records a decision. For information holds images whose alt text already matches, titles that repeat the visible text, and older records kept for history; no action is needed.](../images/diagrams/report-groups.png)

(The diagram above predates Measured.) In short: rule-engine failures,
including those found after clicking, and a few clear failures of other checks
go to Mostly sure. What a browser check measured goes to Measured. Other browser
checks, AI checks, and results a rule engine could not decide go to Not sure,
and records such as matching alt text go to For information.

### The rule in plain words

Every issue row gets exactly one report group, its `review_lane`:

- **[Mostly sure](../glossary.md#mostly-sure) (`likely_barrier`)**: axe-core
  and Alfa `failed` outcomes, including the rows written by the interaction
  probe and by search journeys, the form error check's clear failures
  (`form-error-identification`, the developer's decision, 2026-11-05), and
  two page code rules, `markup-placeholder-only` and
  `markup-label-for-missing`. Nothing else.
- **[Measured](../glossary.md#measured) (`measured`)**: what a browser check
  measured with no model: a keyboard trap, sideways scrolling at 320 px, a
  positive `tabindex`, and audio or video measured playing. Each check's
  `report.yaml` names its rules. A person must still confirm
  each one, so exports and final-export readiness treat this group like Not
  sure.
- **[Not sure](../glossary.md#not-sure) (`expert_review`)**: the
  default. It covers hidden focus, cut-off text, reading order, semantic, and
  protected image rows, the page code check's heading guess, the form error
  check's unclear failures and its rows in reports made before 2026-11-05,
  axe and Alfa `cant_tell` outcomes, and image groups whose alt text is not
  adequate.
- **[For information](../glossary.md#for-information) (`informational`)**: image
  groups whose alt text comparison is `adequate`, a `title` that repeats the
  text it is on, and keyboard and motion rows that hold no measurement, most
  of them from older probe versions.

The group depends only on the pipeline, the rule id, the rule engine's outcome,
whether a keyboard or motion row holds a measurement, and the image
classification and alt adequacy. A finding's
[status](../glossary.md#status) never changes its group. The Issues table,
the issue page header, and the Issue guidance dialog all label the groups
Mostly sure, Measured, Not sure, and For information, the words of
`REVIEW_TYPE_LABEL` in `src/audit/web/frontend/src/lib/terms.ts`.

### Where the code decides

`list_issues` in `src/audit/web/issues.py` builds rows from two functions and
then filters and sorts them. DOM findings are grouped by
`(pipeline, rule_id, outcome_group)`, where `outcome_group` is set for Alfa and
for axe's `cant_tell` results (`grouped_by_rule` in
`src/audit/web/a11y_queries.py`).

`_axe_issue_rows` handles every row in `page_a11y_findings`, and `_review_lane`
gives each group of rows its report group:

| Pipeline | Report group | Confidence |
| --- | --- | --- |
| `axe`, `alfa` | `failed`: `likely_barrier`; `cant_tell`: `expert_review` | `failed` high; `cant_tell` medium |
| `semantic`, `protected_image` | `expert_review` | medium |
| A browser check (`KEYS` in `src/audit/browser_checks.py`) | The rule's `review_lane` in the check's `report.yaml`; `expert_review` for a rule with no entry | The rule's `evidence_confidence` there; medium without one |
| A browser check's rows from before it measured the problem (keyboard and visual) | `informational` | low |

`report.yaml` says which rows are such an older record: a rule the check no
longer looks for (`only_in_older_reports`), or one where no occurrence has the
words the check writes since it measures (`measured_when_it_says`).

The image rule lives in `_image_issue_rows`. An image group is `informational`
when its alt adequacy is `adequate` and `expert_review` otherwise. Unclassified
groups get low confidence, and adequate or unclassified groups lose their WCAG
criterion.

Ordering uses `_LANE_RANK`: Mostly sure first, then Measured, then Not sure,
then For information. `_sort_rows` applies it to the default `priority_desc`
sort and to `priority_asc`, so priority only orders rows within a group. The
`conformance`, `occurrences_desc`, and `pages_desc` sorts ignore the group.

A browser check that is not in `KEYS` cannot save a row
(`upsert_check_finding` in `src/audit/db/repo.py` refuses it).

> **Warning:** another rule engine needs its own branch in `_axe_issue_rows`
> and its own place in `_review_lane`. Without them the app looks for its cards
> among axe's and describes its rows as axe's, under Not sure.

### Downstream consumers

The group feeds these places, so a change to the rule changes all of them:

- **API.** `GET /api/scans/{id}/issues` accepts `review_lane=` with one or more
  of the four code values, separated by commas, and ignores anything else. It
  always returns scan-wide `review_lane_counts` (`api_scan_issues` in
  `src/audit/web/server.py`).
- **Review app.** The `ReviewLane` type in
  `src/audit/web/frontend/src/api/types.ts` drives the Issues table's **How
  sure** column and filter (`LaneTag` in `routes/Issues.tsx`), the issue
  evidence card (`components/IssueEvidence.tsx`), and the dashboard tiles for
  Mostly sure and Not sure (`routes/Dashboard.tsx`).
- **Audit report.** `_bucket_rows_into_cards` in
  `src/audit/exports/audit_report.py` sorts rows into issue cards and
  appendices. The LSA audit report (`exports/lsa_report.py`) uses neither
  the cards nor the group: like the ITS technical review, it lists what a
  person confirmed as a problem (`audit_report.reviewed_locations`),
  whatever the group.
  - Findings already marked `remediated`, `accepted_risk`, or `false_positive`
    move to Appendix A.
  - In a Measured or Not sure group, only `in_progress` findings (an expert
    confirmed the barrier) become an issue card. `new` and `reviewing`
    findings go to Appendix B.
  - A Mostly sure group becomes an issue card only when it has a WCAG criterion
    and is not best practice. Otherwise it goes to Appendix B, along with
    every For information group.
- **Final-export readiness.** `_unreviewed_actionable_evidence_blockers` in
  `src/audit/web/export_readiness.py` blocks a final export while any finding
  behind a Mostly sure, Measured, or Not sure group lacks an expert decision. See
  [False-positive safeguards](#false-positive-safeguards) for the full rule.
- **Exports that list every occurrence.** The CSV, JSON, Jira CSV, and
  Markdown evidence inventory show the group and the short fix steps of each
  occurrence's issue type. `collect_scan` gets both from `page_check_types`
  and `image_types` in `issues.py`, which build them with the code above, so
  these exports decide nothing themselves. `page_check_types` reads one
  occurrence of each rule. If the group of your rule depends on the words of
  its occurrences, add its pipeline there, as for `keyboard` and `visual`.
- **Agent tools.** The read-only report helpers in `src/audit/mcp_server.py`
  keep `review_lane` in their issue rows (`_issue_row`).

### Tests that assert report groups

These tests pin the rule today:

- `tests/unit/test_issues_view.py`:
  - `test_issue_lanes_keep_review_leads_out_of_barrier_totals` (axe and image)
  - `test_adequate_unclassified_image_is_informational_with_real_page_count`
  - `test_list_issues_priority_sort_default` (groups sort first)
  - `test_legacy_keyboard_heuristic_is_informational_not_a_barrier`
  - `test_bidirectional_keyboard_measurement_is_measured_not_a_barrier`
  - `test_legacy_autoplay_markup_is_informational_not_a_barrier`
  - `test_runtime_motion_measurement_is_measured_not_a_barrier`
  - `test_alfa_rows_expose_rule_name_diagnostic_and_outcome_boundary`
- `tests/unit/test_issue_sureness.py` (the Measured group, rule by rule),
  `test_axe_needs_review.py`, `test_form_error_issue.py`, and
  `test_markup_issue.py`, each for its own check.
- `tests/unit/test_alfa_scan_engine.py`, `tests/ui/test_alfa_outcome_routes.py`,
  `tests/ui/test_expert_workbench_routes.py`,
  `tests/ui/test_issue_filter_menu.py`, `tests/ui/test_report_workflow.py`, and
  `tests/ui/test_routes.py` also read `review_lane`.

Known gap:

- `_LAYER_PIPELINES`, `_REVIEW_ONLY_LAYERS`, and `_FINDING_ONLY_LAYERS` in
  `src/audit/quality_benchmark.py` mirror the group rule for the precision
  gate. A comment there asks you to keep them aligned with `issues.py`, but no
  test cross-checks the two, so update both by hand.

## False-positive safeguards

A [false positive](../glossary.md#false-positive) in the Mostly sure group costs
the most trust, because Mostly sure is where people act first. The team's goal is
[zero false positives in the Mostly sure group](../glossary.md#zero-false-positive-goal),
which is why so little besides rule-engine failures goes there. This section
lists what supports that goal and then says plainly what the repo enforces
today.

### Safeguards in the product

- **Four report groups.** Model and heuristic output can only reach Not sure
  or For information. A browser measurement is Measured only when
  its check's `report.yaml` says so of the rule; any other rule stays Not sure. So none of
  them inflates Mostly sure totals.
- **Keyboard: both directions.** The probe reports an element only when 4 Tab
  presses and then 4 Shift+Tab presses all stay on it. The code calls the
  second direction "the precision gate" (`_confirm_reverse_exit_blocked` in
  `src/audit/analyzer/keyboard/probe.py`). Escape and iframe heuristics are no
  longer run, and older rows built on them show as For information.
- **Visual: measured playback.** The motion and audio checks measure
  `currentTime` instead of trusting `autoplay` markup. Older markup-only rows
  show as For information.
- **Visual: started by the page, not by a check.** What already plays is noted
  before the keyboard check (`what_plays` in `visual/probe.py`). A video that
  only a check started is not reported as one that starts by itself.
- **Visual: the page's own pause button.** A video with one is not reported, and
  a control that may be one is named in a Not sure result (`pause_control.py`).
  Its rules come from real pages, which are kept as a labeled set
  (`tests/real_pages/motion_pages.py`).
- **Undecided results stay apart.** What axe or Alfa failed and what it could
  not decide (axe's `incomplete`, Alfa's `cantTell`, both stored as
  `cant_tell`) are separate groups with separate issue keys. The undecided
  ones are never marked Mostly sure.
- **Final-export readiness.** A final (non-draft) export through the API needs
  a completed expert evaluation. It also needs every finding behind every
  Mostly sure, Measured, and Not sure group to be `in_progress`, `remediated`,
  `accepted_risk`, or `false_positive`; For information groups are exempt.
  Otherwise the API returns 409 unless the caller asks for a
  [draft export](../glossary.md#draft-export), which is labeled DRAFT.
- **Status history.** Setting `in_progress`, `remediated`, `accepted_risk`,
  or `false_positive` requires a reason of up to 2,000 characters, with common
  secret and identifier patterns redacted. Every status change is recorded in
  `finding_history` (image findings) or `a11y_finding_history` (page findings)
  with the old and new status, the time, and an actor of `system` or `user`,
  not a named person. The answer "No, not a problem" in the page inspector
  sets `false_positive` and writes its own reason; another answer puts back
  the status from before it (`src/audit/occurrence_reviews.py`).

### Safeguards in the test suite

**Precision gate (`make quality-gate`).** It scores frozen labels in
`tests/quality/corpora/detection_precision_v1.json` (version `1.0.2`, labels
"synthetic by construction"). Overall and in each layer, the false-discovery
rate must stay below 5% and recall at 80% or more, and each layer needs at
least 20 surfaced results and 5 negative controls. The layers are `axe`,
`alfa`, `behavioral` (every browser check), `ocr_vlm` (image, visual), and
`semantic`. The corpus has no samples of the page code check yet.

- The loader also checks dispositions: `behavioral`, `ocr_vlm`, and
  `semantic` outputs must be review leads, and `axe` outputs must be findings.
- It never runs a detector. Each sample stores what Axcess did with it, so a
  detector code change cannot move the result unless someone edits the
  corpus. Treat it as a guard on recorded labels and group policy, not a live
  test of detector behavior.
- CI runs `tests/quality` on every pull request, and that test asserts the
  same gate. The `make quality-gate` command itself is not a CI step.
- Today every layer scores 0 false positives on 20 surfaced samples. One false
  positive in a layer of 20 would be exactly 5% and fail, but a larger layer
  could carry one and still pass. The gate is "below 5%", not zero.

**Detection evaluations (`make detection-evals`).** Its efficacy lane
re-scores the same frozen corpus. Its efficiency and scale lanes time SQLite
writes and the issue projection on synthetic axe rows at 100, 500, and 1,000
pages. Its crawl-coverage lane crawls one small local site over plain HTTP. So
it measures performance and crawling, not detection: it does not render, run
OCR, or call a model. The `detection-evals.yml` workflow runs it on
relevant pull requests, pushes to `main`, a weekly schedule, and on demand. A
second job there runs the form error check in a real browser, on labeled pages
we wrote.

**Real pages (`make real-pages`, on request).** It runs the form error, motion
and document checks on the labeled real pages and files in `tests/real_pages/`.
It visits outside sites, so it never runs in CI. Every new check needs such a set:
see [Building a check](../../AGENTS.md#building-a-check-real-pages-first).

**Export goldens.** Pinned exports in `tests/unit/golden/` and API goldens in
`tests/ui/golden/` turn a change in grouping, bucketing, or labels into a
visible diff, for the pipelines their fixtures seed. The rich export fixture
has no focus, responsive, visual, form error, or page code rows.
`AUDIT_UPDATE_GOLDEN=1` rewrites the goldens. Most of the tests then fail on
purpose and refuse to run under CI (the Tests step of
[the checklist](adding-a-check.md#checklist-a-new-browser-check) names the
ones that do not).

**Live semantic calibration (opt-in).** Run it with
`AUDIT_OLLAMA_LIVE=1 uv run pytest tests/integration/test_semantic_pipeline.py -k live`.
It runs only the 2.4.4 analyzer against the labeled pages in
`tests/fixtures/site/sc_2_4_4/` and asserts precision of at least 85% and
recall of at least 75%. The analyzer uses its registry model (`gemma2:9b`), not
the test's `MODEL` constant, and CI never sets the variable, so it only runs by
hand.

### What the repo enforces today

- **Enforced in code:** only axe and Alfa `failed` outcomes, the form error
  check's clear failures, and two page code rules are Mostly sure issues. A
  browser check's rule with no entry in its `report.yaml` is Not sure.
- **Enforced in CI:** the report group unit tests and the corpus gate in
  `tests/quality` run on every pull request.
- **Enforced for final exports:** an expert decision on every Mostly sure,
  Measured, and Not sure finding. `axcess report export` asks the same API
  routes, so without those decisions the file it saves is a draft, labeled
  DRAFT.
- **Not enforced: zero.** Only the form error and document checks are measured
  on real pages, and only on request. An axe false positive lands in Mostly
  sure until someone marks it `false_positive`.
  The dashboard's Mostly sure tile says to check each one on the page before
  fixing it, in line with the goal.
- **Not visible in the repo:** whether `main` requires CI to pass before a
  merge is a branch-protection setting. A desktop release waits only for the
  app builds, not for CI or the detection evaluations.
