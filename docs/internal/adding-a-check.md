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
  named only by its placeholder, a label tied to no field). The page code
  check keeps each rule's group in `audit/analyzer/markup/base.py` `RULES`.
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

### Why the default for an unknown pipeline is dangerous

`_axe_issue_rows` in `src/audit/web/issues.py` has one branch per known
pipeline and a final `else` meant for axe. Any `pipeline` value without its own
branch falls into that `else` and is treated exactly like axe: issue key
`axe:<rule_id>`, group `likely_barrier`, high confidence, and the summary
"The rule check (axe) found the page code breaks this rule."

So the moment your migration allows a new `pipeline` value, every row it
writes is marked Mostly sure. It counts toward the dashboard's Mostly sure tile,
sorts to the top of the Issues table, and can become an issue card in the audit
report. Meanwhile the issue page looks for its card and its
pages in the image tables, because `rule_meta_for` and `CHECK_TYPES`
(`src/audit/labels.py`) do not know the new value either.

Nothing fails loudly when this happens, because no test covers an unknown
value. Add the branch in the same change as the migration, and add a test that
asserts the group (step 13 below).

## Checklist: a new browser probe

This checklist follows the focus probe (`src/audit/analyzer/focus/`) through
the code. To see one whole check arrive, read commit `d4be9c3d`: it added the
page code check, with no rules yet, from the migration to the switch on the
form. It is older than `build_page_checks` and the action catalogue, so follow
steps 4 and 5 for those. Replace `x` with your pipeline name.

Collect real pages that show the problem before you write the probe, and ask
before you visit them. The rules are in
[Building a check](../../AGENTS.md#building-a-check-real-pages-first).

1. **Analyzer package.** Create `src/audit/analyzer/<x>/` with `__init__.py`,
   `base.py`, and `probe.py`.
   - In `base.py`, copy `FocusFinding`: a frozen dataclass built on
     `BrowserCheckFinding` (`src/audit/analyzer/browser_check_finding.py`),
     which supplies `target_hash` and `to_repo_kwargs()`. Set
     `pipeline: ClassVar[str] = "<x>"`.
   - Prefix every rule id with the pipeline name, like `focus-not-obscured`.
     The dedupe key `UNIQUE (page_id, rule_id, target_hash)` ignores
     `pipeline`, and an upsert conflict does not update it, so a reused rule
     id would merge into another pipeline's row.
   - In `probe.py`, `run(page)` must never raise, because the browser fetch
     relies on it. Catch the error, log it with `check_log.not_run`
     (`src/audit/check_log.py`), and return what you have. Accept
     `suppress_diagnostics`, as the focus probe does: it keeps a signed-in
     page's details out of the log. Bound the work, as the focus probe does
     with its 150-element cap.
   - Name an element with `ELEMENT_PATH_JS`
     (`src/audit/analyzer/element_path.py`), not with a selector of your own.
2. **Storage.**
   - Add a migration pair in `src/audit/db/migrations/`:
     `<number>_<x>_pipeline.sql` and `<number>_<x>_pipeline.rollback.sql`. Take
     the next free number, and look at the open pull requests too, because
     they may already use it.
   - SQLite cannot change a CHECK in place, so copy the newest pair that
     widened the list, today `0038_markup_pipeline.sql` and its rollback
     (`grep -l "pipeline IN" src/audit/db/migrations/*.sql` lists them all).
     It drops the two indexes that name `pipeline`, rebuilds the column with
     every value listed, and puts the indexes back. The rollback deletes the
     new rows first.
   - Before you write it, list the indexes that name `pipeline`, in case a
     later migration added another. SQLite will not drop a column that an
     index names:
     `SELECT name, sql FROM sqlite_master WHERE tbl_name = 'page_a11y_findings' AND type = 'index' AND sql LIKE '%pipeline%';`
   - The [developer guide](developer-guide.md#add-a-migration) shows how to
     apply and roll back a migration safely. Tests pick it up on their own.
     Add a forward and rollback test like
     `tests/unit/test_markup_pipeline_migration.py`.
   - Add `upsert_<x>_finding` to `src/audit/db/repo.py`, delegating to
     `upsert_keyboard_finding(pipeline="<x>")` like `upsert_focus_finding`.
   - Optional: a per-scan coverage counter, so the report can say how many
     pages the check covered. Add a `scans` column, as `0038` does with
     `markup_pages_checked`, and extend the `Literal` and column map in
     `increment_scan_method_coverage`.
3. **Browser fetch.**
   - In `src/audit/crawler/fetcher.py`, add a `FetchResult` field like
     `focus_findings`. With a coverage counter, add one like
     `markup_check_ran` too, so only pages the check read are counted.
   - In `src/audit/crawler/js_fetcher.py`, add a `JsFetcher.__init__`
     parameter, a run step in `_fetch()` inside
     `with live_progress.check("<x>")`, the findings to the screenshot
     candidates, and the field to the returned `FetchResult`.
   - Order matters. A step that resizes the viewport or injects CSS goes after
     the ones that read the page, like the responsive probe. One that loads
     the page again goes last, like the form error check.
4. **Orchestrator wiring** in `src/audit/crawler/orchestrator.py`.
   - Add a `CrawlConfig` flag like `focus_checks_enabled`, and add it to
     `config_json_for_scan`, so every scan records whether the check ran.
   - Build the probe in `build_page_checks`, with
     `suppress_diagnostics=private`, and add it to `PageChecks` and its
     `fetcher_kwargs()`. Public and sign-in scans both get their checks there.
   - Give `create_shared_js_fetcher` in `src/audit/protected/session.py` a
     `<x>_probe` parameter and pass it on to `JsFetcher`. Without it, every
     sign-in scan stops with a `TypeError`.
   - Write `_persist_<x>` with the `@_batched_writes` decorator, like
     `_persist_focus`. Call it from `_process_job` when `render_mode == "js"`
     and the flag is on. With a coverage counter, copy `_persist_markup`,
     which counts the page too.
   - Add the check to the lists of what a scan runs: `_tracked_checks` (the
     running scan's pages-by-checks table), and `_log_check_plan` and
     `_browser_checks_on` with `_BROWSER_CHECKS` (the log says why a check did
     not run).
   - The checks' counters on `CrawlSummary`, such as `keyboard_pages_probed`,
     are read only by tests now. Add one only if your integration test needs
     it.
5. **The setting: its default, API, command, and form.**
   - Default: `skip_<x>` under `public` in `src/audit/rules/scan_defaults.json`,
     and under `sign_in` only if a sign-in scan starts with another value.
     Write the reason in `src/audit/scan_defaults.py`. The form, the API, and
     the command all read that file, and a request that leaves the setting
     out gets its value, so choose it on purpose.
   - Server, in `src/audit/web/scan_settings.py`: the `skip_<x>` field of
     `ScanFormSettings`, its line in `snapshot_from_config`, and the flag in
     `build_crawl_config`. The snapshot is an allow-list, so a setting left
     out of it is not prefilled when someone chooses "Change settings first".
   - Sign-in scans: the same field on `LocalLoginScanRequest` in
     `src/audit/web/server.py`, with its default from `SIGN_IN_DEFAULTS`. The
     rest of their settings and checks come from `build_crawl_config` and
     `build_page_checks`, as a public scan's do.
   - Command: `<x>_check: bool | None = _choice("skip_<x>", "...")` in
     `ScanChoices` in `src/audit/actions/catalogue.py`. `axcess scan start`,
     `axcess sign-in open`, and the tools for AI agents (`axcess mcp`) all come
     from it, and its help text reads the default from the file. Write it
     again in `SignInOpen`, with `_sign_in_choice`, only when a sign-in scan
     has another default or needs other words. No test fails when a setting
     has no option.
   - Protected scans run only axe-core, Alfa, and the keyboard, responsive,
     and focus probes, plus the protected image lead. They build their own
     config in `src/audit/web/protected_api.py` and run checks in the
     companion. If your check belongs there, every one of these closed lists
     needs the new value, or its rows show as "unavailable" or are rejected:
     - the probe build in `_ProtectedBrowserCrawler.crawl` and the index
       rows in `_index_findings_from_result`, in
       `src/audit/protected/companion.py`;
     - `ProtectedIndexPipeline` in `src/audit/protected/models.py`;
     - the source layer set in `_protected_issue_group_payload` in
       `src/audit/web/protected_api.py`;
     - `_PIPELINE_LABELS` in `src/audit/protected/export.py`;
     - the `ProtectedIssueIndexGroup.source_layer` union in
       `frontend/src/api/types.ts`, and `SOURCE_LABEL` in
       `frontend/src/routes/ProtectedIssueIndex.tsx`;
     - the protected pipeline enum in `tests/ui/golden/api_openapi.json`
       (step 12 regenerates it).
   - Review app, under `src/audit/web/frontend/src/`: the `NewScanPayload`
     and `LocalLoginScanPayload` types in `api/types.ts`; `SETTING_KEYS`,
     `toLocalLoginPayload`, `SwitchKey`, `SWITCH_FIELDS`, and `CHECKS` in
     `components/newScan/scanPolicy.ts` (`CHECKS` feeds every check count
     and the summary in `ScanSummaryCard.tsx`); the switch in
     `ChecksGroup.tsx`; and, in `copy.ts`, the label and hint in `SWITCHES`
     and the short name in `RAIL_LABELS`. Searching the frontend for
     `skip_focus` finds every spot except the `SwitchKey`, `CHECKS`,
     `SWITCHES`, and `RAIL_LABELS` entries, which are keyed `focus`.
6. **Report group branch** in `src/audit/web/issues.py`. Do this in the same
   change as the migration.
   - Add `elif pipeline == "<x>":` to `_axe_issue_rows`. Set
     `issue_key = f"{pipeline}:{raw_rule_id}"`, a default title, and an
     `evidence_summary` that tells a reviewer what to confirm. Leave
     `review_lane` at its `expert_review` default unless you decided on Mostly
     sure above. For Measured, add the rule to `_MEASURED_RULES` instead.
   - Add `"<x>"` to the pipeline tuples in `rule_meta_for` and
     `_axe_issue_rows`, which find a card by its criterion.
   - A criterion that only WCAG 2.2 has is best practice in a WCAG 2.1 scan.
     The code does this for 2.4.11 alone (`_WCAG22_ONLY_FOCUS_SC`), so extend
     it if your check is about another one.
7. **Report card.**
   - Add an entry under `semantic_criteria:` in
     `src/audit/rules/audit_report.yaml`, keyed by the WCAG success criterion.
     Probe rows find their card by criterion, so one card covers every rule
     id for that criterion.
   - If two of your rules need different cards for one criterion, or a rule
     has no criterion, give each rule its own card, as the page code check
     does: `markup_rules:` in that file, read by `_markup_card` in
     `issues.py`.
   - Copy the fields of the `"2.4.11"` card, from `title` through
     `confidence_default`. No test notices a browser check's rule with no
     card.
   - Add the same key to `src/audit/rules/lsa_report.yaml`: the card's fix and
     check in a few words, for the LSA audit report's cells. Its header gives
     the fields and limits. `tests/unit/test_lsa_report_texts.py` fails for a
     card with no short text.
   - A rule with no WCAG criterion also needs an entry in
     `src/audit/rules/best_practices.yaml`: its Category on the LSA form, and
     the W3C page that says it. Read the page first. Without one, the report has
     nothing to cite for it. `tests/unit/test_best_practices.py` expects the axe
     and page code rules only, so add yours to its list.
   - Leave `rules/remediation.yaml` alone; it holds image-of-text hints only.
8. **Coverage.**
   - In `src/audit/rules/wcag_coverage.yaml`, update `method`, `pipelines`,
     and `confidence` for the criterion. The file's header explains each
     value.
   - No written rule picks `method` and `confidence` for a browser probe, and
     today's values differ. The responsive criteria (1.4.4, 1.4.10, and
     1.4.12) are `automated` with `high` confidence, while the keyboard and
     focus criteria (2.1.2, 2.4.3, and 2.4.11) are `partial` with `medium`,
     although none of these rows lands in Mostly sure. Agree on the values in
     review, and never claim more than the probe can show.
   - Three different fields are called confidence. The matrix `confidence`
     here is what the public site's coverage page shows ("How sure the checks
     are: High").
     A card's `confidence_default` in `audit_report.yaml` is what the audit
     report shows on the issue card. An issue's `evidence_confidence`, set
     in `issues.py`, is what the review app shows on the issue page.
   - Add the name to `PIPELINES` in `src/audit/coverage_matrix.py`, or the
     loader rejects the matrix.
   - Update `SHIPPED_PIPELINE_SCS` in `tests/unit/test_coverage_matrix.py`.
   - In `src/audit/web/coverage_status.py`, add a `SHIPPED` entry and update
     any `ROADMAP` item the check delivers. The in-app Product roadmap page
     (`/tracking`) shows both; the public site shows only the roadmap.
   - In `src/audit/web/coverage_checks.py`, `PLAIN` says in a few words what
     Axcess does for each criterion, for the app's Coverage page. Update the
     criterion's words.
9. **Methods used and rescan comparison.**
   - Add a row to `_methods_used` in `src/audit/web/server.py`. It feeds the
     Overview's "What was checked" table.
   - In `src/audit/web/comparison.py`, extend the `Pipeline` literal and
     `_FLAGS`. `PIPELINES` there follows `CHECK_TYPES` (step 11). Rows whose
     pipeline is not in it are silently left out of the comparison.
   - If you added a counter, add it to `_COUNTERS`. If you did not, add the
     pipeline to the set in `_coverage` of checks with no recorded coverage;
     otherwise `_coverage` looks it up in `_COUNTERS` and raises `KeyError`.
   - A report made before your check has no flag for it. Say that the check
     did not run, as `_coverage` and `_method_coverage` do for `markup`.
10. **Frontend types and labels**, under `src/audit/web/frontend/src/`:
    - the `DetectionPipeline` union in `api/types.ts`;
    - the check's name in `CHECK_LABEL` in `lib/terms.ts`. Every screen shows
      it, and `make typecheck` fails until it is there;
    - the `ScanMethodCoverage.key` union in `api/types.ts`, if you added a
      row to `_methods_used`. It is a closed union, so add the key there
      before `METHOD_PIPELINE`, or `make typecheck` fails;
    - `METHOD_PIPELINE` in `components/MethodCoverageLedger.tsx`;
    - `PIPELINE_KEYS` and `SETTING_NAMES` in `routes/Compare.tsx`. A missing
      entry shows the stored key on the Compare reports page;
    - `CHECK_NAME` in `components/ScanProgress.tsx`, so the running scan's
      pages-by-checks table has a column for it. The column also needs the
      `_methods_used` row, and the key in `_tracked_checks` (step 4);
    - `HOW` in `components/coverage/ChecksView.tsx`, which says on the Coverage
      page how each check works;
    - a card in `CHECK_CARDS` in `site/src/pages/coverage.astro`, keyed as in
      `_methods_used`: the "What was checked" table links each row to
      `coverage/#check-<key>`, and `make site-test` fails without it.
11. **Exports.**
    - In `src/audit/labels.py`: `CheckType`, `CHECK_TYPES`, and
      `CHECK_LABEL`, the check's interface name as `CHECK_LABEL` in
      `lib/terms.ts` gives it (`tests/unit/test_check_types.py` compares
      them). Every export takes its check names from there. The issue page,
      Compare reports, the audit report, the ITS technical review and the LSA
      audit report look a check's occurrences up by it.
    - `_PIPELINE_COVERAGE` in `src/audit/exports/audit_report.py`.
    - The exports find a row's card with `rule_meta_for` in `issues.py`, the
      same lookup the issue page uses (`_meta_for_row` in `audit_report.py`
      calls it), so a card added for step 7 reaches the audit report and the
      LSA audit report's fix options with no export change. Adding your pipeline to
      `rule_meta_for` is the only step.
    - Alfa rows use the `alfa_rules:` cards, for guidance only: an Alfa issue
      keeps the title and criterion Alfa reported (`_ALFA_OWN_FIELDS`).
12. **Goldens.** `tests/ui/golden/api_openapi.json` pins the pipeline
    enums, and a new probe can also change the export goldens. Regenerate
    them with:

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
13. **Tests and fixtures.**
    - Fixture pages in `tests/fixtures/site/<x>/`, with failing and clean
      cases, like the focus probe's `obscured.html` and `clean.html`. Add a
      cut-down copy of every real page the check got wrong.
    - An integration test like `tests/integration/test_focus_probe.py`, and a
      unit test for the dataclass like `tests/unit/test_keyboard_probe_base.py`.
    - A report group test like `tests/unit/test_markup_issue.py` that asserts
      `review_lane`, `evidence_confidence`, `issue_key`, and the card fallback.
      `tests/unit/test_issue_sureness.py` names every Measured rule, so add
      yours there if it is one.
    - Optional: rows in `tests/support/rich_scan.py`, so the export goldens
      cover the pipeline. It seeds no focus, responsive, visual, form error, or
      page code rows today.
    - The setting in `_CUSTOM_FORM` in `tests/unit/test_scan_settings.py`, with
      a value that is not its default, so a dropped or reversed setting fails.
      That file also fails while the setting is missing from the defaults or
      from `LocalLoginScanRequest`.
    - A route test that the setting reaches `CrawlConfig`, like the
      `skip_focus` case in `test_api_create_scan_respects_whole_host` in
      `tests/ui/test_routes.py`.
    - Decide whether `tests/integration/test_crawl_end_to_end.py` should turn
      the probe off. Only `test_crawl_discovers_hash_router_pages` turns the
      browser probes off, one by one. The other tests that open a browser use
      `CrawlConfig`'s own defaults, so a probe that is on there runs in them.
14. **Precision corpus.**
    - Add the pipeline to the right layer in `_LAYER_PIPELINES` in
      `src/audit/quality_benchmark.py`, usually `behavioral`, or the loader
      rejects its samples. If your check changes the group policy, update
      `_REVIEW_ONLY_LAYERS` or `_FINDING_ONLY_LAYERS` to match `issues.py`;
      no test checks that for you.
    - Add labeled samples to `tests/quality/corpora/detection_precision_v1.json`
      and bump `corpus_version`. Also update the corpus's `producers` entry
      for the layer so it names your probe; today `behavioral` reads "Axcess
      keyboard, responsive, focus, and deterministic motion probes".
    - Update the pinned version and pipeline set in
      `tests/quality/test_detection_precision_gate.py`.
    - Follow [the corpus rules](../../tests/quality/README.md): never relabel
      a sample to make the gate pass.
    - The corpus catches regressions. It does not say how well the check works:
      that comes from a labeled set of real pages in `tests/real_pages/`
      (`make real-pages`, run only on request, never in CI).
15. **Glossary.** If the check introduces a term people will see in the app or
    a report, add it to [the glossary](../glossary.md) and link to it
    everywhere else. Check that the Measured, Not sure and Browser check
    entries still describe what goes there.
16. **Public site.** The numbers and criteria on the
    [What Axcess checks](https://lsa-mis.github.io/axcess/coverage/) page come
    from `wcag_coverage.yaml` and `coverage_status.py`, through
    `site/export_data.py`.
    - Add the check's name to `CHECK_LABEL` in `site/src/pages/coverage.astro`
      and `site/src/pages/volume.astro`, and to `PIPELINE_NAMES` in
      `site/volume.py`.
    - Update the hand-written copy that lists the checks. In `coverage.astro`:
      the `CHECKS` table (including its Siteimprove and axe DevTools columns)
      and the How sure cards. Elsewhere: `CHECKS` in
      `site/src/pages/how-it-works.astro`, and the answers in
      `site/src/data/questions.ts`.
    - Run `make site-test`. Nothing it builds is committed, as
      [Editing the public site](../../CONTRIBUTING.md#editing-the-public-site)
      explains.
17. **These docs.** Add the check to the tables in
    [Detection pipelines](detection-pipelines.md): the pipelines, the default
    states, and where the code decides the report group.
18. **Other docs that list the checks by hand.**
    - [The coverage tracker](../coverage-tracker.md): its table of shipped
      checks and its roadmap. `coverage_status.py` describes the same data
      but does not generate this file.
    - The list of checks in the [README](../../README.md).
    - [Reading your report](../reading-your-report.md), where it says what
      "What was checked" shows.
    - The report groups diagram, if your check changes what a group holds.
      Follow the [diagram sources guide](../images/diagrams/source/README.md),
      copy the new PNG to `site/public/diagrams/`, and update its alt text
      everywhere it appears: `README.md`, `docs/reading-your-report.md`, and
      [Detection pipelines](detection-pipelines.md).
19. **Desktop build.** `desktop/backend.spec` lists the data folders the
    packaged app includes, by hand. If your probe reads any file that is not
    Python (JavaScript, JSON, or a prompt), add its folder to `datas` and
    check a packaged build with `make desktop-backend`. A desktop release does
    not wait for CI, as [Releases](releases.md#what-does-not-gate-a-release)
    explains, so get CI and the browser suites green first.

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

Follow the Alfa template, then work through the browser probe checklist for
everything downstream:

- An analyzer and evidence parser like `src/audit/analyzer/alfa.py` and
  `alfa_evidence.py`, with any runner kept in its own folder like
  `src/audit/alfa_runner/`.
- A worker that checks the crawler's own tab, at load and in each page state a
  click opens, like `alfa_worker.py` and `alfa_states.py`. Build it in
  `build_page_checks`, and save its results from `_process_job`.
- Its own upsert and counters, like `upsert_alfa_finding` and
  `increment_scan_alfa_counters` in `repo.py`. Each row says `failed` or
  `cant_tell` in the `engine_outcome` column, which is already there.
- A migration that widens the pipeline CHECK, as in step 2.
- An explicit branch in `_axe_issue_rows`. The Alfa branch sets Mostly sure only
  for `failed`. `grouped_by_rule` (`src/audit/web/a11y_queries.py`) gives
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
| `uv run pytest tests/unit/test_issues_view.py tests/unit/test_<x>_issue.py` | Report groups, issue keys, and card fallbacks, including your new group test. |
| `uv run pytest tests/integration/test_<x>_probe.py` | The probe against its fixture pages in a real browser. Needs Playwright Chromium from `make setup`. |
| `make quality-gate` | The precision corpus loads and passes, and its pins match. |
| `make detection-evals` | The efficacy, efficiency, and scale gates. Reports land in `artifacts/detection-evals/`. |
| `uv run pytest tests/unit/test_export_goldens.py tests/ui/test_api_contract.py tests/ui/test_api_surface.py` | Export and API goldens still match. |
| `uv run pytest tests/unit/test_coverage_matrix.py`, then `make site-test` | The coverage matrix loads, and the public site builds from it and passes its tests. |
| `make a11y-check` | The review app's axe tests, if you changed the New scan form. |
| `make test` | Everything. Run it when a change crosses the crawler, storage, or UI, which a new probe always does. |

Before you ask for review, add the `run-browser-tests` label to the pull
request. Probe tests are browser tests, which CI runs on a pull request only
when it carries that label, as
[What CI runs](../../CONTRIBUTING.md#what-ci-runs) explains.
