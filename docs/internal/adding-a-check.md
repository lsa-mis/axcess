# Adding or tuning a check

This guide walks you through adding a new check to Axcess or changing how an
existing one behaves. It assumes you already have a working setup from
[CONTRIBUTING.md](../../CONTRIBUTING.md). For what each pipeline does today
and how results are assigned to report groups, see
[Detection pipelines](detection-pipelines.md).

Code references name files and functions rather than line numbers, because
line numbers drift. When a step says "like the focus probe", open that file
and copy its shape.

## Decide the report group first

Before you write any code, decide which report group your check's results
belong in. The group decides where people act first, so it matters more than
any threshold.

- **[Mostly sure](../glossary.md#mostly-sure) (`likely_barrier`)** is only for a
  fixed, machine-testable rule that failed. Today that means axe-core
  violations, Siteimprove Alfa `failed` outcomes, the form error check's clear
  failures, and the page code check's two facts of the page code (a field
  named only by its placeholder, a label tied to no field). Each browser check
  names its rules' groups in its own `report.yaml`.
- **[Measured](../glossary.md#measured) (`measured`)** is for what a browser
  check measured with no model, such as sideways scrolling at 320 px. Add a
  rule here only after its results held up on real pages: three rules were
  taken back out in November 2026, after a real report showed false ones.
  Exports treat this group like Not sure.
- **[Not sure](../glossary.md#not-sure) (`expert_review`)** is for anything else
  a person has to confirm: a measurement not yet shown to be right on real
  pages, heuristics, anything a model judged, and results a rule engine could
  not decide (Alfa `cantTell`, axe "needs review"). Almost every new check
  starts here.
- **[For information](../glossary.md#for-information) (`informational`)** is for
  records that show a check ran and found nothing to fix, such as an image
  whose alt text already matches its words.

A useful test: if you cannot name a fixed rule whose failure is a real
barrier every time, the check does not go to Mostly sure. Browser probes repeat
reliably, but they do not see every interaction state or how assistive
technology behaves, which is why the keyboard, focus, responsive, and visual
probes go to Measured or Not sure.
Keeping Mostly sure this narrow is how we work toward the
[zero false positive goal](../glossary.md#zero-false-positive-goal).

### A pipeline that is not listed

Every browser check is listed in `KEYS` in `src/audit/browser_checks.py`. The
table takes any name (migration `0059`), so the code refuses one that is not
listed when it saves (`upsert_check_finding` in `src/audit/db/repo.py`). A
rule with no entry in its check's `report.yaml` is Not sure, so nothing a new
check finds can be Mostly sure by accident.

Another rule engine is not in that list, and needs its own code in `issues.py`
([below](#another-rule-engine)). Without it, `_axe_issue_rows` describes the
engine's rows as axe's.

## Checklist: a new browser check

A browser check is one folder, `src/audit/analyzer/<key>/`:

| File | What it holds |
| --- | --- |
| `probe.py`, `base.py` | How it finds the problems, its rule ids and its finding. |
| `check.py` | The check in the one form that a scan runs: when it is needed, and how it runs on a page and in a page state. |
| `check.json` | Its name, its settings, and the controls that New scan has for them. The server and the app both read it. |
| `report.yaml` | Every word a report shows for it, how sure Axcess is of each rule, and the guidance cards. |

Two things are not in the folder, on purpose. The order the checks run in is in
`page_checks.py`, because each check leaves the page as the next one needs it.
And the folder describes its controls on New scan, but holds no code for them:
Axcess draws them, so that every check's controls look and work the same, with
the keyboard and a screen reader too.

Everything else reads those files: the saving and the page counts, the log, the
issue list, "What was checked", Compare reports, the page inspector, every
export, the Coverage and Product roadmap pages, and the packaged app. A new
check needs no database migration, and no change to the crawler, to
`issues.py` or to an export.

`tests/unit/test_browser_checks.py` names most of what was forgotten. The focus
check (`src/audit/analyzer/focus/`) is the smallest one to copy.

Collect real pages that show the problem before you write the probe, and ask
before you visit them. The rules are in
[Building a check](../../AGENTS.md#building-a-check-real-pages-first).

1. **The probe.** Write `base.py` and `probe.py`.
   - In `base.py`, copy `FocusFinding`: a frozen dataclass built on
     `BrowserCheckFinding` (`src/audit/analyzer/browser_check_finding.py`),
     which supplies `target_hash` and `to_repo_kwargs()`. Set
     `pipeline: ClassVar[str] = "<key>"`.
   - Name each rule id in a constant that begins with `RULE_`, and begin the id
     with the check's name, like `focus-not-obscured`. The dedupe key
     `UNIQUE (page_id, rule_id, target_hash)` ignores `pipeline`, so a reused
     rule id would merge into another check's row.
   - In `probe.py`, catch an error, log it with `check_log.not_run`
     (`src/audit/check_log.py`), and return what you have. Accept
     `suppress_diagnostics`, as the focus probe does: it keeps a signed-in
     page's details out of the log. Bound the work, as the focus probe does
     with its 150-element cap.
   - Name an element with `ELEMENT_PATH_JS`
     (`src/audit/analyzer/element_path.py`), not with a selector of your own.
2. **`check.py`.** Write a `BrowserCheck` (`src/audit/analyzer/browser_check.py`
   says what each part is for).
   - `build(setup)` makes it from the scan's settings. `setup.private` is a
     sign-in scan: pass it to the probe as `suppress_diagnostics`.
   - `needed(holds)` is the quick question before it runs: could it find
     anything here? Say no only when it could find nothing at all.
   - `run(page, visit)` returns a `CheckResult`. Its `answered` says whether
     the page counts as checked: `(PAGES,)` when the check gave an answer,
     also when it found nothing, and empty when it failed. An answer is written
     down (`page_progress`), and the check does not run on this page again when
     the scan stops in the middle of it. Say `unfinished` when a part of the check
     got no answer: what it found is saved, and it runs again on such a page.
   - In a page state (`visit.in_state`), judge only the part that the click
     opened (`src/audit/analyzer/revealed.py`).
   - An error that gets out costs the page only this check, and is logged.
3. **`check.json`.** `label` is the check's name in the app. `settings` and
   `new_scan` are step 6. The others are optional; `CheckInfo` says what each
   means.
4. **`report.yaml`.** `CheckWords` says what each part is for, and refuses a
   file that lacks one.
   - Under `rules`, name only a rule that is not simply Not sure with medium
     confidence, or that needs its own words.
   - Under `cards`, write one card for each WCAG criterion, or one for a rule by
     its id when it needs its own or has no criterion. The fields are those of
     the cards in `src/audit/rules/audit_report.yaml`, whose top says how to
     write one. `in_short` is the same in a few words for the LSA audit report;
     the top of `lsa_report.yaml` gives its limits.
   - A rule with no WCAG criterion also needs an entry in
     `src/audit/rules/best_practices.yaml`: its Category on the LSA form, and
     the W3C page that says it. Read the page first. Add the rule to the list in
     `tests/unit/test_best_practices.py`.
   - A criterion that only WCAG 2.2 has is best practice in a WCAG 2.1 scan.
     The code does this for 2.4.11 alone (`_WCAG22_ONLY_FOCUS_SC` in
     `issues.py`), so extend it if your check is about another one.
5. **The lists.** Add the key to `KEYS` in `browser_checks.py`, where lists and
   reports show it, and to `web/frontend/src/lib/browserChecks.ts` in the same
   place. Then put the class in the orders at the top of
   `src/audit/analyzer/page_checks.py`: when it runs on a page, when it runs in
   a page state, and whose pictures come first. Read the reasons there. A check
   that resizes the window goes after those that read the page, and one that
   loads the page again goes last. Add the key to `_CHECKED_ORDER` in
   `src/audit/web/server.py`, the order of "What was checked".
6. **The settings and their controls**, in `check.json` too. From them Axcess
   makes the fields of `CrawlConfig`, of a report's stored settings and of the
   API, the options of `axcess scan start` and `axcess sign-in open`, the inputs
   of the tools for AI agents, and what New scan shows. So there is nothing to
   write in any of those. `src/audit/check_settings.py` says what each part
   means, and refuses a file that is not whole. A check with one switch needs
   this much:

   ```json
   {
     "label": "Contrast check",
     "settings": {
       "contrast_check": {
         "default": true,
         "help": "Check that text stands out from its background."
       }
     },
     "new_scan": {
       "controls": [
         {
           "switch": "contrast_check",
           "label": "Check that text stands out from its background",
           "hint": "Measures the text over pictures too. Adds about 1 second per page."
         }
       ]
     }
   }
   ```

   - The first setting turns the check on. The others count, and show, only
     while it is on. The name is the same everywhere. Only the checks from
     before 2026-12-31 have `stored_as`, `option` and a `skip_` name.
   - A setting is on or off (`"switch"`), a whole number with `least` and `most`
     (`"number"`), or a word from `one_of`. A word, or two settings that make
     one decision, is a question with `answers`, each with the settings it
     `sets`. The form error check has one.
   - The first setting's `default` is also what a request gets that leaves the
     setting out, so choose it on purpose. `default_signed_in` is for a sign-in
     scan. Give `when_not_said` when an older report that says nothing of the
     check means something else, as it does for a check that presses things.
   - Write the words by [the guide](../plain-language.md): what the check finds,
     and what its name suggests but it does not find. `help` is for the command
     and for agents, `hint` for New scan. `help_signed_in` and `hint_signed_in`
     say what more it means there, such as acting as the person signed in.
     Never leave out a risk.
   - `"group": "local_ai"` puts the check under **Local AI checks**.
     `"in_quick_retry": false` leaves it out of a quick retry.
   - Put your reasons in `why`, beside what they explain. Nothing shows it.
   - `check.py` reads a setting with `setup.setting("<its stored name>")`.
   - A check that is not in `FIRST` in `components/newScan/checkSettings.ts`
     comes after the others on New scan.
7. **Coverage.**
   - In `src/audit/rules/wcag_coverage.yaml`, update `method`, `pipelines`,
     and `confidence` for the criterion. The file's header explains each
     value. No written rule picks them for a browser check, and today's values
     differ, so agree on them in review, and never claim more than the check
     can show.
   - Three different fields are called confidence. The one here is what the
     public site's coverage page shows ("How sure the checks are: High"). A
     card's `confidence_default` is what the audit report shows on the issue
     card. A rule's `evidence_confidence` is what the app shows on the issue
     page.
   - Update `SHIPPED_PIPELINE_SCS` in `tests/unit/test_coverage_matrix.py`,
     any `ROADMAP` item in `src/audit/web/coverage_status.py` that the check
     delivers, and the criterion's words in `PLAIN` in
     `src/audit/web/coverage_checks.py`.
   - `HOW` in `components/coverage/ChecksView.tsx` says how each check works, on
     the app's Coverage page.
8. **Hosted sign-in scans, if the check belongs there.** They run only axe-core,
   Alfa, and the keyboard, responsive, and focus checks, plus the protected
   image lead. Each of these closed lists needs the new value, or its rows show
   as "unavailable" or are rejected:
   - the checks built in `_ProtectedBrowserCrawler` in
     `src/audit/protected/companion.py`, and the settings in
     `src/audit/web/protected_api.py`;
   - `ProtectedIndexPipeline` in `src/audit/protected/models.py`;
   - the source layer set in `_protected_issue_group_payload` in
     `protected_api.py`;
   - `_PIPELINE_LABELS` in `src/audit/protected/export.py`;
   - the `ProtectedIssueIndexGroup.source_layer` union in `api/types.ts`, and
     `SOURCE_LABEL` in `routes/ProtectedIssueIndex.tsx`.
9. **Tests and fixtures.**
   - Fixture pages in `tests/fixtures/site/<key>/`, with failing and clean
     cases, and a cut-down copy of every real page the check got wrong.
   - An integration test like `tests/integration/test_focus_probe.py`, and one
     for page states in `tests/integration/test_state_checks.py`.
   - `tests/unit/test_issue_sureness.py` names every rule that is Mostly sure
     or Measured, so add yours there if it is one.
   - The setting in `_CUSTOM_FORM` in `tests/unit/test_scan_settings.py`, with
     a value that is not its default, so a dropped or reversed setting fails.
   - Decide whether `tests/integration/test_crawl_end_to_end.py` should turn
     the check off. Its other tests use `CrawlConfig`'s own defaults.
   - The goldens. `tests/ui/golden/api_openapi.json` pins the API, and a new
     check can also change the export goldens. Regenerate them with:

     ```bash
     AUDIT_UPDATE_GOLDEN=1 uv run pytest tests/ui/test_api_surface.py \
       tests/ui/test_api_contract.py tests/unit/test_export_goldens.py \
       tests/unit/test_audit_report.py tests/unit/test_exports_csv_json.py \
       tests/unit/test_exports_jira_markdown.py
     ```

     The API surface and contract tests and `test_export_goldens.py` write
     their goldens and fail on purpose (under `CI` they refuse to write).
     `test_audit_report.py`, `test_exports_csv_json.py`, and
     `test_exports_jira_markdown.py` write theirs and pass, with no `CI`
     guard. Either way, review `git diff tests/ui/golden tests/unit/golden`,
     then run the same tests again without the variable.
10. **Precision corpus.** The `behavioral` layer takes every browser check.
    - Add labeled samples to `tests/quality/corpora/detection_precision_v1.json`
      and bump `corpus_version`. Name your check in the layer's `producers`
      entry. Update the pinned version and pipeline set in
      `tests/quality/test_detection_precision_gate.py`.
    - Follow [the corpus rules](../../tests/quality/README.md): never relabel
      a sample to make the gate pass.
    - The corpus catches regressions. It does not say how well the check works:
      that comes from a labeled set of real pages in `tests/real_pages/`
      (`make real-pages`, run only on request, never in CI).
11. **Public site.** Its numbers come from `wcag_coverage.yaml` and
    `coverage_status.py`, through `site/export_data.py`. The rest is written by
    hand:
    - the check's name in `CHECK_LABEL` in `site/src/pages/coverage.astro` and
      `volume.astro`, and in `PIPELINE_NAMES` in `site/volume.py`;
    - in `coverage.astro`, its card in `CHECK_CARDS` (each row of "What was
      checked" links to it, and `make site-test` fails without it), its row in
      `CHECKS`, and the How sure cards;
    - `CHECKS` in `site/src/pages/how-it-works.astro`, and the answers in
      `site/src/data/questions.ts`.

    Run `make site-test`. Nothing it builds is committed, as
    [Editing the public site](../../CONTRIBUTING.md#editing-the-public-site)
    explains.
12. **Docs that list the checks by hand.** The tables in
    [Detection pipelines](detection-pipelines.md) and
    [the coverage tracker](../coverage-tracker.md), the
    [README](../../README.md), [the glossary](../glossary.md) for a new term,
    and [Reading your report](../reading-your-report.md). If the check changes
    what a report group holds, update the report groups diagram too: follow the
    [diagram sources guide](../images/diagrams/source/README.md), copy the new
    PNG to `site/public/diagrams/`, and update its alt text everywhere.
13. **Desktop build.** `desktop/backend.spec` takes every check's `check.json`
    and `report.yaml`. If your probe reads any other file that is not Python,
    add it to `datas` and check a packaged build with `make desktop-backend`. A
    desktop release does not wait for CI, as
    [Releases](releases.md#what-does-not-gate-a-release) explains, so get CI and
    the browser suites green first.

## Adding axe rules or another engine

### New axe rules

New axe rules need no registration. They come from the committed bundle
`src/audit/web/static/axe.min.js` (axe-core 4.10.2), and `AxeAnalyzer` picks
them by the tags of the scan's WCAG version and level, plus `best-practice`.
axe's default exclusions still apply, so experimental and deprecated rules
never run.

- **Upgrading axe** means replacing that file, then running
  `node scripts/build_axe_rule_catalog.mjs`, which writes the list of rules the
  app shows. Treat it as a producer change: update the `producers` entry in the
  precision corpus and bump `corpus_version`, as
  [DETECTION_EFFICACY.md](../../DETECTION_EFFICACY.md) asks.
- **Cards.** Every axe failure already lands in Mostly sure, and a result axe
  could not decide in Not sure; a card makes them readable. Every rule a scan
  can run has one under `axe_rules:` in `audit_report.yaml`, keyed by rule id,
  and so does every Alfa rule the runner selects, under `alfa_rules:`. After an
  axe or Alfa upgrade, `tests/unit/test_guidance_cards.py` names any new rule
  with no card; write it from the rule's own documentation, then its short text
  in `rules/lsa_report.yaml` (an Alfa rule's also has a `name`). For a new axe
  best practice, `tests/unit/test_best_practices.py` also asks for an entry in
  `rules/best_practices.yaml`. Without a card, the row's title falls
  back to axe's own help text with no what, why, or fix, and the audit report
  marks the card "Human review needed".
- **Card values win.** A card's `wcag_sc` and `wcag_level` override what axe
  stored. No axe card does this now: `tabindex` and `heading-order` once did,
  and show as Best practice, as axe tags them.
- **Coverage.** If a rule changes what Axcess can say about a criterion,
  update `wcag_coverage.yaml` too.

### Another rule engine

A rule engine is not a browser check: it runs on every page and in every page
state, and its rules come from outside Axcess. Follow the Alfa template:

- An analyzer and evidence parser like `src/audit/analyzer/alfa.py` and
  `alfa_evidence.py`, with any runner kept in its own folder like
  `src/audit/alfa_runner/`.
- A worker that checks the crawler's own tab, at load and in each page state a
  click opens, like `alfa_worker.py` and `alfa_states.py`. Build it in
  `build_page_checks`, and save its results from `_process_job`.
- Its own upsert and counters, like `upsert_alfa_finding` and
  `increment_scan_alfa_counters` in `repo.py`. Each row says `failed` or
  `cant_tell` in the `engine_outcome` column, which is already there.
- Its name in the lists that `alfa` is in. Search `src/audit/` for `"alfa"`:
  `CHECK_TYPES` in `labels.py`, `comparison.py`, `_methods_used` in `server.py`
  and `_LAYER_PIPELINES` in `quality_benchmark.py` are among them. In the app,
  the types in `api/types.ts` lead to the rest. The tables need no migration.
- Its own place in `_review_lane` and an explicit branch in `_axe_issue_rows`.
  Alfa is Mostly sure only for `failed`. `grouped_by_rule` (`src/audit/web/a11y_queries.py`) gives
  `cant_tell` rows a group of their own for every pipeline, so a failure and a
  "cannot tell" result never share an issue.
- Engine selection through `scan_engine`: in `scan_settings.py`, the form, and
  the command's `--rule-check` (`rule_check` in `ScanChoices`).
- A decision about coverage credit. `PIPELINES` in `coverage_matrix.py` has no
  `alfa`, so the coverage matrix credits no criterion to Alfa today.

## Adding a semantic analyzer

The docstring in `src/audit/analyzer/semantic/registry.py` and
`src/audit/analyzer/semantic/prompts/README.md` describe these steps. This list
also corrects the places where they have drifted.

1. **Analyzer class.**
   - Write `src/audit/analyzer/semantic/analyzers/sc_<n>_<n>_<n>.py`. Copy
     `sc_2_4_6.py`: a subclass of `PromptedAnalyzer` (`semantic/base.py`),
     which takes the model and loads the prompt. Set `criterion_sc` and
     `prompt_name`, and write `analyze`.
   - Reuse `str_or_default`, `normalize_confidence`, and `hash_target` from
     `semantic/base.py`.
   - Fail soft: when a request to the model fails, log a warning, skip it, and
     return what the others found.
   - Export the class from `analyzers/__init__.py`.
2. **Register it.** Add a `{sc: cls}` row to `_REGISTRY` in `registry.py`.
   Today it holds 1.2.1, 2.4.4, 2.4.6, and 3.3.2. A requested criterion with
   no row is logged as `semantic.unknown_criterion` and skipped.
3. **Prompt.** Add `semantic/prompts/sc_<n>_<n>_<n>_<slug>.txt` with an
   `{elements}` placeholder. The file is filled with `str.format`, so write
   literal braces as `{{` and `}}`. Ask for a top-level `violations` array,
   which is what all four analyzers parse; the README's output schema
   (`overall_violation`, `violated_elements`) does not match the code.
4. **Extraction.** Reuse or add a function in `semantic/extractor.py`:
   `extract_links`, `extract_headings`, `extract_form_fields`, or
   `extract_media`. Cap the elements per page, as the existing analyzers do
   (40 to 60). Anything past the cap is dropped with only a log line. Split the
   rest into requests that fit the model with `plan_batches`, and hold each
   answer to `violations_schema`, both in `semantic/budget.py`.
5. **Report card.** Add an entry under `semantic_criteria:` in
   `audit_report.yaml`, keyed by criterion, and its short text to
   `lsa_report.yaml`. Without a card, the rows are titled
   "WCAG SC <sc> (LLM-detected)" with no what, why, or fix;
   `tests/unit/test_guidance_cards.py` fails for an analyzer with no card.
6. **Model pick (optional).** Add a `criteria:` entry in
   `src/audit/rules/analyzer_models.yaml`; otherwise the analyzer uses the
   `text` default. See [Model settings](#model-settings).
7. **Default criteria.** The default list is `CrawlConfig.semantic_criteria`
   in `src/audit/crawler/orchestrator.py`, not `src/audit/config.py` as the
   prompts README says. It already names 11 criteria, and 7 of them (2.4.9,
   2.4.10, 2.5.3, 1.3.5, 1.3.1, 4.1.2, and 1.1.1) have no analyzer, so each
   crawl logs and skips them. Nothing sets another list, so registering an
   analyzer for one of those 7 turns it on in every scan that runs the AI
   review.
8. **Tests and fixtures.**
   - A unit test with a fake provider, like
     `tests/unit/test_semantic_sc_2_4_6.py`.
   - Fixture pages in `tests/fixtures/site/sc_<n>_<n>_<n>/`.
   - Registry behavior in `tests/unit/test_semantic_runner_and_registry.py`.
   - Only 2.4.4 has a live calibration against labeled pages; consider a
     labeled set for yours.
9. **Coverage.**
   - `wcag_coverage.yaml` for the criterion.
   - In `coverage_status.py`, the `ROADMAP` item and the semantic `SHIPPED`
     entry, whose `scs` text and "Four per-criterion analyzers are registered"
     note are written by hand.
   - The semantic description in `_methods_used` (`server.py`), which names
     the topics covered.
10. **Precision corpus.** Add labeled samples for `semantic:<sc>` to the
    `semantic` layer and bump `corpus_version`.
11. **Report group.** Nothing to do: semantic rows always go to Not sure.
12. **Desktop build.** Nothing to do: `desktop/backend.spec` includes
    `analyzer/semantic/prompts`.

## Tuning a check

### Where thresholds live

| Check | Setting and current value | Where |
| --- | --- | --- |
| OCR text candidate | `ocr_min_confidence` 60 (mean word confidence), `ocr_min_word_count` 3 | `Settings` in `src/audit/config.py`, read from `AUDIT_OCR_MIN_CONFIDENCE` and `AUDIT_OCR_MIN_WORD_COUNT`; `build_crawl_config` copies them into `CrawlConfig`. |
| axe and Alfa level | `axe_level` "AA" | `CrawlConfig`; `axcess scan start --level`; form "Standard to check against". |
| Keyboard | `DEFAULT_STUCK_THRESHOLD` 4, `DEFAULT_MAX_FOCUSABLE` 50 | `src/audit/analyzer/keyboard/probe.py`; `keyboard_probe_max_focusable` in `CrawlConfig`. No option. |
| Focus | `MAX_FOCUSABLE` 150, `_WALK_BUDGET_MS` 15,000 for both walks through the page, `_OVERLAY_SETTLE_MS` 600 for a bar that is still moving | `src/audit/analyzer/focus/probe.py` |
| Responsive | `_REFLOW_VIEWPORT` 320 x 900, `_ZOOM_VIEWPORT` 640 x 450, `_OVERFLOW_TOLERANCE_PX` 8, clipping over 4 px in `_CLIP_HELPERS_JS`, `_MAX_ELEMENTS_SCANNED` 2000, `_MAX_CLIP_CANDIDATES` 200, `_MAX_OFFENDERS_PER_CHECK` 5, spacing values in `_TEXT_SPACING_CSS` | `src/audit/analyzer/responsive/probe.py` |
| Visual | 350 ms sample, playback advance over 0.05 s, audio over 3 s, video over 5 s or repeating (all in `_MOTION_JS`); a pause button up to 64 px from its video (`NEAR` in `pause_control.py`); `_MAX_BLOCKS` 60 for reading order | `src/audit/analyzer/visual/` |
| Interaction | `DEFAULT_MAX_CLICKS` 100, `DEFAULT_MAX_REPEATED` 20, `DEFAULT_MAX_DEPTH` 5, `DEFAULT_TIMEOUT_S` 120 | `src/audit/analyzer/interaction/probe.py`; `interaction_max_*` in `CrawlConfig`. No option. |
| Page code | `MAX_ELEMENTS` 5000, `MAX_RESULTS_PER_RULE` 50, `MAX_STYLED_HEADINGS` 20 | `src/audit/analyzer/markup/probe.py` and `base.py` |
| Form errors | `DEFAULT_MAX_FORMS` 5, `DEFAULT_SETTLE_MS` 1200, `DEFAULT_TIMEOUT_S` 30, `DEFAULT_MAX_SENDS` 25 | `src/audit/analyzer/forms/probe.py` |
| Semantic | `MAX_MEDIA_PER_CALL` 40, `MAX_LINKS_PER_CALL` 50, `MAX_HEADINGS_PER_CALL` 60, `MAX_FIELDS_PER_CALL` 50; `semantic_concurrency` 1 | Each analyzer module in `src/audit/analyzer/semantic/analyzers/`; `CrawlConfig`. |
| Alfa | `alfa_timeout_s` 75; `MAX_FINDINGS` 200, `MAX_EVIDENCE_BYTES` 4000 | `CrawlConfig`; `src/audit/alfa_runner/evidence.mjs` |
| Search journeys | `max_result_pages` 3 (1 to 5), `max_results` 20 (1 to 50), `timeout_ms` 5000 (500 to 15000), set per scan | `SearchConfig` in `src/audit/crawler/search.py` |
| Image alt adequacy | `_ADEQUATE_RATIO` 85, `_PARTIAL_RATIO` 55 | `src/audit/synthesizer/alt_compare.py` |
| Image priority and severity | `CLASSIFICATION_WEIGHTS`, `ADEQUACY_WEIGHTS`, severity cutoffs 8, 5, and 2 | `src/audit/synthesizer/priority.py` |
| Image fix hints | First matching `(classification, adequacy)` rule wins; `*` is a wildcard | `src/audit/rules/remediation.yaml` |
| Issue priority | `_PRIORITY_BASE` for the rating, more for pages and occurrences, times `_PRIORITY_CONFIDENCE_FACTOR`; the Issues table shows High from 6 and Medium from 3 | `_priority` in `src/audit/web/issues.py`; `priorityTier` in `routes/Issues.tsx` and `components/IssueEvidence.tsx`. Priority orders rows only within a report group. |

A threshold change changes what a detector reports, so treat it like a test
contract. [Prompt versioning](#prompt-versioning) below explains what that
means here.

### Model settings

- `src/audit/rules/analyzer_models.yaml` is read by
  `src/audit/analyzer/model_registry.py`, which caches it for the life of the
  process. Tests call `reset_cache()`.
- `get_pick` resolves a model in this order: `criteria[<sc>]`, then
  `defaults[<kind>]`, then a hard-coded fallback. The desktop app's AI setup
  replaces every pick with its one text model (`CrawlConfig.semantic_model`).
- Only the semantic analyzers read this file. The `text` default is
  `gemma2:9b`, with a comment calling it a temporary demo pin to flip back to
  `qwen2.5:7b-instruct`. 2.4.4 uses `gemma2:9b`; 1.2.1, 2.4.6, and 3.3.2 use
  `qwen2.5:7b-instruct`.
- The semantic health check needs the `text` default's exact tag in Ollama's
  `/api/tags`. Without it the whole semantic pass is skipped with a
  `semantic.unavailable` warning, whatever the per-criterion picks say.
- `make fetch-analyzer-models` pulls the `required` and `recommended` tiers:
  `qwen3-vl:2b-instruct`, `qwen2.5:7b-instruct`, `qwen2.5-vl:7b`,
  `qwen2.5-coder:7b-instruct`, and `llama3.2:3b-instruct`. It does not pull
  `gemma2:9b`, so pull that yourself or change the `text` default.
  `make fetch-models` pulls only `qwen3-vl:2b-instruct` and `moondream:2b`.
- The vision pipelines ignore `analyzer_models.yaml`. The image-of-text
  classifier and the reading-order check both use `AUDIT_VLM_MODEL` (default
  `qwen3-vl:2b-instruct`) through `CrawlConfig.vlm_model`. The YAML's `vision`
  defaults and its `"1.4.5"` entry are read by no scan pipeline.
- The classifier's prompt file comes from `AUDIT_VLM_PROMPT_NAME` (default
  `classify_v1.txt`). Ollama's address, `AUDIT_OLLAMA_BASE_URL` (default
  `http://localhost:11434`), is shared by the vision and semantic passes. A
  sign-in scan with the vision model on refuses to start unless the AI service
  is on this computer.

### Prompt versioning

- **Image classifier.** The prompt is
  `src/audit/analyzer/vlm/prompts/classify_v1.txt`. Its version is `v1-` plus
  the first 12 hex characters of the prompt's SHA-256 (`prompt_content_version`
  in `src/audit/analyzer/ollama_base.py`). Each image's `analyses` row stores
  `{"ocr", "vlm", "prompt"}` in `model_versions_json`, unique per image and
  version set, so a new prompt or model adds a row instead of overwriting one.
- **Semantic analyzers.** They compute `prompt_version` the same way, but
  nothing stores it, because `upsert_semantic_finding` has no prompt or model
  column. The prompts README says the hash is stored; that section is out of
  date.
- **Reading-order check.** Its prompt is the inline `_PROMPT` string in
  `src/audit/analyzer/visual/probe.py`, with no version at all.
- **The scan record.** `scans.config_json` (`config_json_for_scan`) records
  which checks were on, the axe level, the interaction limits, and the search
  setup. It records no model name, prompt, semantic criteria list, OCR
  threshold, or keyboard focusable cap.

So a completed report cannot tell you which model or prompt produced its
semantic or reading-order findings. When you change a model, prompt,
threshold, or expected result, treat it as a test contract, as
[DETECTION_EFFICACY.md](../../DETECTION_EFFICACY.md) asks. Explain why, bump
`corpus_version`, and follow [the corpus rules](../../tests/quality/README.md).

## Verification before merging

Run the standard gates in [CONTRIBUTING.md](../../CONTRIBUTING.md) first. For a
change to a check, also run the commands that match what you touched:

| Command | What it shows |
| --- | --- |
| `uv run pytest tests/unit/test_browser_checks.py` | A browser check is in every place that must know it. |
| `uv run pytest tests/unit/test_issues_view.py tests/unit/test_issue_sureness.py tests/unit/test_guidance_cards.py tests/unit/test_lsa_report_texts.py` | Report groups, issue keys, and the cards with their short texts. |
| `uv run pytest tests/integration/test_<x>_probe.py` | The probe against its fixture pages in a real browser. Needs Playwright Chromium from `make setup`. |
| `make quality-gate` | The precision corpus loads and passes, and its pins match. |
| `make detection-evals` | The efficacy, efficiency, and scale gates. Reports land in `artifacts/detection-evals/`. |
| `uv run pytest tests/unit/test_export_goldens.py tests/ui/test_api_contract.py tests/ui/test_api_surface.py` | Export and API goldens still match. |
| `uv run pytest tests/unit/test_coverage_matrix.py`, then `make site-test` | The coverage matrix loads, and the public site builds from it and passes its tests. |
| `make a11y-check` | The review app's axe tests, if your check has a new control on New scan. |
| `make test` | Everything. Run it when a change crosses the crawler, storage, or UI, which a new probe always does. |

Before you ask for review, add the `run-browser-tests` label to the pull
request. Probe tests are browser tests, which CI runs on a pull request only
when it carries that label, as
[What CI runs](../../CONTRIBUTING.md#what-ci-runs) explains.
