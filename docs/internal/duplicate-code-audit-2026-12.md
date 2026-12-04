# Duplicate code audit, December 2026

Where Axcess keeps two or more copies of the same logic, and which copy
each one should become. Found on 2026-12-04 by a copied-block search over
`src/` (8 or more matching lines, comments and imports ignored) and by
reading the code for logic that does the same job in different words.

Everything here was found by reading the code. None of the "bug" rows has
been reproduced by running Axcess yet; reproduce each one before fixing it.

The rule being applied is the one in AGENTS.md on branch `code-refactor`:
when two paths should behave the same, share one piece of code and delete
the copy.

## 1. Copies that already behave differently

| # | What | Copies | How they differ | Best version |
| --- | --- | --- | --- | --- |
| 1 | List of check types (`pipeline` values) | `web/issues.py:732`, `exports/audit_report.py:1519` and `:1646`, `web/comparison.py:30` and `:49`, `web/protected_api.py:1192` | `issues.py` gained `"forms"` on 2026-10-20 (cf6e77da); `audit_report.py` did not. **Likely bug:** in the exported audit report a form error issue takes the image branch of `_locations_for_ids`, which looks its `page_a11y_findings` ids up in the image `findings` table, so it shows no locations or another image's. `_methods_line` also leaves the form error check out. | One tuple of check types, defined once next to the check names (see 6), with `issues.py`'s contents. |
| 2 | Building the checks for a scan | `crawler/orchestrator.py:631-770` (public scan), `web/server.py:5345-5448` (desktop sign-in scan), `protected/companion.py:533-560` (hosted companion) | The sign-in copy never passes `idle_timeout_ms`, so a sign-in scan waits up to 10 s per page (`js_fetcher._IDLE_TIMEOUT_MS`) where a public scan waits 2.5 s (`CrawlConfig.js_idle_timeout_ms`). It skips `keyboard_probe_max_focusable` (same default today) and fails the whole scan when the axe bundle is missing, where the orchestrator records a note and goes on. | The orchestrator's. The sign-in scan should pass `run_crawl` its signed-in browser (context and tabs) and let `run_crawl` build the checks, with a `private` flag for `suppress_diagnostics` and the private Alfa and form checks. |
| 3 | Building a scan's settings (`CrawlConfig`) | `web/server.py:5073` (`_build_crawl_config`), `web/server.py:1971` (sign-in), `web/protected_api.py:1041` (hosted) | The sign-in copy does not set `semantic_model=ai_semantic_model(settings)`, so in the desktop app a sign-in scan's AI review uses the built-in default model, not the one chosen in AI setup. | `_build_crawl_config`, taking a Pydantic request model (as the sign-in endpoint already does, AGENTS.md rule 4), with the sign-in scan stating only its real differences (`browser_only`, `documents_signed_in`, `resumable=False`, the local model service, `vlm_concurrency=1`, screenshots tied to stored pages). |
| 4 | Element locator (CSS selector) built in the page | `analyzer/markup/probe.py:54`, `analyzer/forms/probe.py:206`, `analyzer/interaction/probe.py:209` and `:275` | Markup and form checks use an `id` even when the page repeats it (a real-page pattern), so the locator can point at the wrong element; they stop climbing once the path is unique. Click-Through uses an `id` only when it is unique, but always climbs to the top, giving long, fragile locators. | A mix: Click-Through's unique-id test plus the markup check's stop-when-unique. One JavaScript helper string, shared by all four. |
| 5 | Closing a menu on Escape, outside press or outside focus | `components/table/FilterMenu.tsx:140`, `components/LinkMenu.tsx:170`, `components/ExportMenu.tsx:274` | FilterMenu ignores focus jumping to `<main>` when an option's text is pressed (it swallowed the click); LinkMenu and ExportMenu ignore focus landing on `<body>` when the window is focused again. Each lacks the other's guard. | One shared hook with both guards. |
| 6 | Names of the checks shown to people | `frontend/src/lib/terms.ts` `CHECK_LABEL`; `exports/its_review.py:192`; `exports/jira_export.py:54`; `exports/markdown_report.py:25`; `exports/audit_report.py` `_PIPELINE_LABEL`; `protected/export.py:32`; labels written inline in `web/server.py` `_methods_used` | Jira, Markdown, the audit report and the hosted export still say "Semantic analyzer", "Keyboard probe", "Reflow and zoom probe", against docs/plain-language.md ("AI review", "Keyboard check", "Zoom and layout check"). | `CHECK_LABEL` in terms.ts. On the Python side, one table in `audit/labels.py`, whose docstring already says it exists so "the exports, and the CLI cannot drift into different names". `its_review.py` already mirrors it correctly. |
| 7 | Is this AI service address on this computer? | `web/server.py` `_local_login_ollama_url`, `web/protected_api.py` `_is_loopback_ollama_url` | The desktop copy accepts `localhost` and rewrites it to the literal `127.0.0.1`; the hosted copy refuses `localhost` (to avoid a second DNS lookup). Both are safe. | The desktop copy: it pins the literal address, so it gives the same protection without refusing Ollama's usual `http://localhost:11434`. |
| 8 | "Revealed by" when a rule-check occurrence is saved again | `db/repo.py` `upsert_axe_violation` and `upsert_keyboard_finding` | Both comments say "first write wins". axe leaves the column alone (it does); the probes use `COALESCE`, which fills an empty first value later. Harmless today (only the form error check sets it). | axe's: never update the column. |
| 9 | Fallback help link for a check finding | `analyzer/responsive/base.py`, `analyzer/visual/base.py`, `analyzer/focus/base.py` | Responsive falls back to the WCAG 2.1 Understanding pages, visual to WCAG 2.2. | WCAG 2.2, through the shared base class in 10. |

## 2. Copies that still match (tidy, no behaviour change)

| # | What | Copies | Best version |
| --- | --- | --- | --- |
| 10 | `target_hash` and `to_repo_kwargs` of each browser check's finding | `analyzer/keyboard/base.py`, `responsive/base.py`, `focus/base.py`, `visual/base.py` | The keyboard check's (the documented one), as one base class with `pipeline` set by each check. |
| 11 | `_str_or_default`, `_normalize_confidence`, `_hash_target` and the constructor of each AI review check | `analyzer/semantic/analyzers/sc_1_2_1.py`, `sc_2_4_4.py`, `sc_2_4_6.py`, `sc_3_3_2.py` | `sc_2_4_4.py`'s (same behaviour, the only one with docstrings), moved to one shared module. Also delete `sc_2_4_4.py.bak`, committed by mistake in 9533bdfc. |
| 12 | "Pages this appears on" table, with its own sort and search | `routes/ImageDetail.tsx:301-470`, `routes/DocumentDetail.tsx:327-500`, `components/IssuePagesTable.tsx` | Image and Document are the same table with one different column and empty-table sentence: one component with those two as props. `IssuePagesTable` can share its sort and search helpers. |
| 13 | Ending a scan's row (status, finish time, page count, pages found) | `orchestrator._finalize_scan`, Stop (`web/server.py:2970`), clean-up of scans left running (`:4652`), public start-up failure (`:5208`), `_finish_local_login_scan` | One `end_scan(conn, scan_id, status, reason=None)` in `db/reports.py`. The public failure path should use the `scan_id` it already has instead of looking the row up by address. |
| 14 | "One atomic write" transaction helper | `occurrence_reviews.py` `_write`, `db/repo.py` `_status_transaction`, `protected/repository.py` `_immediate_transaction_if_needed` | Any one of them (identical), in `audit/db`. |
| 15 | Fixed lists of document check names | `linked_files/formats.py` `FailedCheck`, `linked_files/pdf_check.py` `ALL_CHECKS` | Keep `ALL_CHECKS` for its order, checked against `FailedCheck` by a test. |

## 3. Overlapping views (a product decision, not a refactor)

`routes/A11yByRule.tsx` ("Rule check issues by rule") and
`routes/GroupedFindings.tsx` ("Images, grouped by issue type") share five
copied blocks, and both repeat the Issues page, whose issue is by
definition one rule or one image group (AGENTS.md). The server side is
already shared (`issues.py` calls `a11y_queries.grouped_by_rule` and
`image_findings_queries.grouped_by_remediation`). Whether to keep these
views is the developer's call ("One control, one job" in AGENTS.md).

## 4. Looked at and left alone

- The `upsert_*_finding` wrappers in `db/repo.py` already pass through to
  one function; only the argument list repeats.
- The Ollama clients already share `OllamaBase`; only constructor
  arguments repeat.
- `cli.py`'s companion commands repeat typer option declarations.
- `ai/hardware.py` defines the Windows memory structure twice (total and
  free memory).
- The Google sign-in "What happens" panel appears in `GoogleSignInCard` and
  `LocalLoginScan` with different steps on purpose (a sign-in scan has two
  windows); the start and reopen wording is already shared.
- `protected/companion.py` has its own crawl loop. Part of that is
  deliberate (it keeps no page code). Revisit after 2 and 3.

## Status, 2026-12-04 (branch `code-refactor`)

Done, one commit each, each with its own test or before-and-after check:

| # | Now |
| --- | --- |
| 1 | `audit.labels.CHECK_TYPES` and `PAGE_CHECK_TYPES`. The export bug is fixed. |
| 2 | `run_crawl` builds the checks for both scans (`build_page_checks`, `PageChecks`); the sign-in scan passes only `signed_in_fetcher`. |
| 3 | `_sign_in_crawl_config` starts from `_build_crawl_config`. |
| 4 | `audit.analyzer.element_path.ELEMENT_PATH_JS`. |
| 5 | `hooks/useDismiss.ts`. |
| 6 | `audit.labels.CHECK_LABEL`, kept in step with `terms.ts` by a test. |
| 7 | `audit.ai.model_client.loopback_url` and `is_literal_loopback_url`; the companion's copy was a third. |
| 8 | Probe saves keep the first "revealed by", as axe does. |
| 9, 10 | `audit.analyzer.browser_check_finding.BrowserCheckFinding`. |
| 11 | `semantic/base.py`: `PromptedAnalyzer` and the answer helpers; the `.bak` file is gone. |
| 12 | `components/AppearsOnPagesTable.tsx` for the image and document pages. |
| 13 | `audit.db.reports.end_scan`, for six paths (there were six, not five). |
| 14 | `write_batch(conn, immediate=True)`. |
| 15 | Left as it is: `ALL_CHECKS` is already typed as `FailedCheck` values, so the type check enforces it. |

Still to decide or do:

- Section 3 (the two grouped views): left alone at the developer's request.
- The hosted companion's own crawl loop and its smaller set of checks
  (`protected/companion.py`). It never stores page code, so merging it
  into `run_crawl` is a security design question, not a refactor.
- The site sign-in session (`protected/session.py`) and the Google
  sign-in session (`linked_files/google_session.py`) repeat one window
  lifecycle (open, reopen, scan mode, hidden browser, close). Wait for the
  window colour work, which changes both files.
- The public scan endpoint checks its form by hand; the sign-in endpoint
  uses a Pydantic model (AGENTS.md rule 4). One request model for both
  would remove the last copy of the scan options.
- The form error check's labelled set of real pages has not been rerun
  after the locator change (item 4); it visits outside sites and runs on
  request.
