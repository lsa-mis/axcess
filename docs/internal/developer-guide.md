# Developer guide

This guide is for people who change Axcess code. It covers where things live,
the conventions, running scans from the command line, recipes for common
changes, and how the tests work. Setup and the quality gates are in the
[contributing guide](../../CONTRIBUTING.md), and the
[architecture guide](architecture.md) explains how a scan flows from crawl to
report.

## Project layout

```text
src/audit/
  cli.py                      the `audit` command (typer)
  config.py                   Settings from AUDIT_* environment variables
  logging.py                  structlog setup and the web server's log file
  blob_store.py               BlobStore: content-addressed files in data/blobs/
  coverage_matrix.py          loads rules/wcag_coverage.yaml
  evaluation.py               expert evaluation records and manual checks
  quality_benchmark.py        labeled corpus precision gate (make quality-gate)
  detection_evals.py          efficacy, efficiency, and scale evals
  desktop_server.py           desktop sidecar: migrate, then serve on loopback
  mcp_server.py               read-only report tools; no transport yet

  crawler/
    orchestrator.py           run_crawl: queue, workers, per-page pipeline
    url_policy.py             normalize, scope, blocklist, compare_key, address patterns
    robots.py                 RobotsChecker (per-origin cache)
    fetcher.py                StaticFetcher (httpx) and FetchResult
    js_fetcher.py             JsFetcher (Playwright Chromium) and in-browser checks
    render_detect.py          is_js_only, is_challenge_response
    rate_limit.py             HostLimiter (token bucket and semaphore)
    search.py                 configured search journeys
    sitemap.py                finds and reads the site's sitemaps (read_site_sitemaps)

  extractor/
    html_images.py            extract_image_refs(body, base_url)
    svg_text.py               find_inline_svg_text(body)
    downloader.py             ImageDownloader and DownloadedImage
    once.py                   OncePerScan: each image's work done once, not once a page
    pipeline.py               process_page: per-page image glue

  browser_checks.py           the list of browser checks, and what each one's files say
  analyzer/
    browser_check.py          the one form of a browser check (BrowserCheck, CheckResult)
    page_checks.py            the order they run in, on a page and in a page state
    state_checks.py           the browser checks in the page states a click opened
    axe.py                    AxeAnalyzer: runs the bundled axe-core
    alfa.py                   Alfa availability, worker environment, result parsing
    alfa_worker.py            AlfaWorker: snapshots in the scan tab, rules in alfa_runner/worker.mjs
    alfa_evidence.py          bounds and parses Alfa evidence
    keyboard/                 keyboard trap check
    responsive/               reflow, 200% zoom, and text spacing checks
    focus/                    focus not obscured and positive tabindex checks
    visual/                   motion, autoplay audio, meaningful sequence
    forms/                    form error check
    markup/                   page code check
                              (each of these six: probe.py, check.py, check.json, report.yaml)
    interaction/              click-through check and its network guard
    semantic/                 AI language checks: analyzers/, prompts/, registry.py
    ocr/                      run_tesseract and OcrPool
    vlm/                      VlmProvider, OllamaProvider, vision.py, prompts/
    ollama_base.py            shared Ollama client (retries, health check)
    model_registry.py         model picks from rules/analyzer_models.yaml
    model_registry_dump.py    prints the model matrix (make list-analyzer-models)

  synthesizer/
    alt_compare.py            AltAdequacy, compare(), worst()
    priority.py               image priority score and severity_for
    rules.py                  RemediationRules loader
    findings.py               synthesize_findings (image findings)
    diff.py                   compute_diff and materialize_history (images)

  db/
    schema.py                 connect(db_path): WAL, foreign keys, busy timeout
    migrations/               yoyo .sql files, each with a .rollback.sql
    repo.py                   typed upsert helpers
    queue.py                  enqueue, lease, complete, reclaim_expired

  exports/
    collector.py              collect_scan: shared data for every export
    csv_export.py
    json_export.py
    jira_export.py
    markdown_report.py        evidence inventory
    outcome.py                how sure Axcess is and how to fix it, in words (Jira, evidence inventory)
    lsa_report.py             LSA audit report (format xlsx): the College of LSA's form, filled in
                              (its formulas: tests/support/sheet_calc.py)
    pictures.py               small copies of saved images, for a row of an Excel export
    its_review.py             U-M ITS Technical Review template, filled in
    templates/                the ITS template, kept as the team supplied it
    audit_report.py           audit report (Markdown)
    interaction_coverage.py   click-through coverage text (LSA audit report, audit report, Jira)
    webhook.py                env-gated webhook; nothing calls it yet

  web/
    server.py                 FastAPI app factory (create_app): /api/* and the app
    issues.py                 unified issue projection (list_issues)
    a11y_queries.py           queries and grouping for page_a11y_findings
    image_findings_queries.py queries and grouping for image findings
    comparison.py             rescan comparison between two reports
    export_readiness.py       final or draft export gating
    page_inspector.py         page and DOM inspector renderer
    coverage_status.py        shipped checks and roadmap for /tracking and the site
    protected_api.py          protected companion API
    protected_auth.py         identity checks for protected routes
    static/axe.min.js         bundled axe-core 4.10.2, the engine scans use
    frontend/                 React app (Vite, Tailwind), served at /app/
      src/routes/             one component per page
      src/components/         shared components
      src/api/                typed client (client.ts) and types (types.ts)
      dist/                   npm run build output (not committed)

  protected/                  login-scan browser session and protected companion
    session.py                visible sign-in browser and session handoff
    egress.py                 network policy for login and companion browsers
    companion.py              the protected companion's worker
    crypto.py, vaults.py, repository.py, retention.py, redaction.py, export.py,
    handoff.py, local_ai.py, models.py

  rules/
    wcag_coverage.yaml        per-criterion coverage matrix (WCAG 2.2 A and AA)
    audit_report.yaml         issue cards: titles, why it matters, fix steps
                              (a browser check's cards are in its own report.yaml)
    lsa_report.yaml           the same cards in a few words, for the LSA audit report
    best_practices.yaml       the page to cite where there is no WCAG criterion (ARIA, W3C)
    remediation.yaml          image hints keyed on (classification, adequacy)
    analyzer_models.yaml      model picks for the AI checks

  alfa_runner/                Node runner for Siteimprove Alfa (make alfa-install)

desktop/                      Electron shell: main.cjs, runtime.cjs, updates.cjs
site/                         public site generator (build.py) and its pages
scripts/                      fixture site server, model fetch, export diff
tests/
  unit/                       fast, hermetic
  integration/                real crawls of tests/fixtures/site
  ui/                         FastAPI routes, plus Playwright and axe-core
  quality/                    labeled detection corpus and its gates
  fixtures/                   fixture site, sample evidence images, Vue search app
  support/                    shared test helpers (export rendering, goldens)
```

## Conventions

- **Strict typing.** mypy runs in strict mode on `src/audit` (`mypy.ini`), in
  CI and in `make typecheck`. No `Any` unless you justify it with a comment.
- **Explicit imports.** No `from foo import *`. Use absolute imports from
  `audit.*`.
- **Dataclasses for value objects.** Freeze them where the thing is
  conceptually immutable (`HostScope`, `ExportFinding`, `FetchResult`).
- **Module-level functions for anything that must be picklable.** The OCR
  process pool dispatches `audit.analyzer.ocr.tesseract.run_tesseract`
  directly.
- **Logs are structlog.** Write `log.info("namespace.event", key=value)` and
  keep event names lowercase and dotted. Every log line from a crawl carries
  its `scan_id`.
- **Tests are specific about what they verify.** Unit tests use `tmp_db` (a
  fresh migrated SQLite database) and `tmp_path` (a fresh blob folder).
  Integration tests serve `tests/fixtures/site` from a standard library HTTP
  server on a spare port.
- **Browser tests share one Chromium per module, never a context.** Open
  pages through the module's own `page` fixture (tests/integration, built on
  `browser.new_context()`) or through `new_page` (tests/ui); either way each
  test gets a context of its own, closed when it ends. Playwright only works
  on the event loop that launched it, so mark the module
  `pytestmark = pytest.mark.asyncio(loop_scope="module")` and give async
  fixtures that touch the browser `loop_scope="module"`. Never put a bare
  `@pytest.mark.asyncio` on such a test: it overrides the module's mark, and
  the test would hang instead of failing, so collection refuses it.

## Running gates

Every `make` gate, what it runs, and which ones CI runs are listed in the
[contributing guide](../../CONTRIBUTING.md#quality-gates). Two settings matter
while you code:

- Ruff selects E, W, F, I, B, C4, UP, N, S, SIM, RET, and RUF, with a
  100-character line limit (`.ruff.toml`). Under `tests/`, `assert` and
  hard-coded test passwords are allowed (S101, S106, S107).
- mypy checks `src/audit` only. Tests are not type-checked.

## Running scans from the command line

Scans are started with the `axcess` command (next section), through the
server, as the app does: `uv run axcess scan start URL`. Its options are New
scan's choices, with the same defaults (`src/audit/rules/scan_defaults.json`, and
a browser check's own `check.json`);
`uv run axcess scan start --help` lists them, such as `--max-pages`,
`--ignore-robots`, `--click-through` / `--no-click-through` and the checks to
run. `axcess scan status` follows a running scan, `axcess scan stop` stops it
and `axcess scan continue 12` adds to report 12 the pages it found but did
not visit and the documents it did not check (`--max-pages`, `--max-depth`,
`--max-documents` for this run; `--no-pages` or `--no-documents` to leave
one out). While a scan runs, `scan start` and `scan continue` put the new
one in line instead of refusing it: it starts by itself when the scans before
it end (`audit.web.scan_queue`). The line is kept in the database
(`waiting_scans`, migration 0056), so it outlives a quit and its first scan
starts when the server starts again. So restarting a server in the middle
of a scan carries that scan on: stop the scan first if you do not want that.
A scan that used a sign-in waits for `axcess scan continue`, which opens the
sign-in window again. `axcess scan waiting` lists the line and
`axcess scan cancel-waiting 3` takes one out. A scan with a
browser window (`--show-browser` or `--minimize-browser`) waits at a bot check
for a person to pass it there; `axcess scan skip-bot-checks 12` makes it go on
without passing it. To try a scan
without touching a real site, run `make fixture-site` and scan
`http://127.0.0.1:8000/`.

The `audit` command, installed by `make setup`, now only runs the server and
looks after hosted sign-in scans:

| Command | What it does |
| --- | --- |
| `audit serve` | Serves the review app, by default at `http://127.0.0.1:8765/`, and prints a one-time link that opens it |
| `audit protected-maintenance` | Runs the retention cleanup for protected reports |
| `audit protected-companion pair` or `run` | The companion commands for [protected scans](protected-scans.md) |

Its `crawl`, `export`, `status` and `synthesize` commands were removed on
2026-12-10 (plan step 13): they wrote the database themselves, a second way to
do what the server does. What they did is now `axcess scan start`,
`axcess report export`, `axcess scan status` and `axcess report list`. Two
things went with them: the `markdown` evidence inventory file (the API still
has it, `/api/scans/{id}/export/markdown`) and recomputing a report's image
findings without a new scan (`synthesize`), which no route does.

### Addresses with wildcards

New scan's address, `axcess scan start` and `axcess sign-in open` take a
site name with wildcards (decided 2026-12-10). They work as in a file name
on an operating system (Python's `fnmatch`): `*` is any text, dots
included, `?` one character, `[12]` one of a set, `[!1]` or `[^1]` one
not in it. Two additions:

| Address | Scans | Starts at |
| --- | --- | --- |
| `*.bus.umich.edu` | `bus.umich.edu` and every site under it | `bus.umich.edu`, or `www.bus.umich.edu` when the first has no DNS address |
| `bus*.umich.edu` | `bus.umich.edu`, `business.umich.edu`, `bus1.umich.edu` | the "Site to start at" field (`--start-at`) |
| `*.bus.umich.*` | the same, with any public ending (`.com`, `.co.uk`) | "Site to start at", with a warning |

- A leading `*.` also turns "Follow links to subdomains" on, and turning
  the switch off in the form takes the `*.` away (`withAddressRules`).
- The organization's name must be written out: `bus*`, `*bus`, `*.edu`
  and `*.co.uk` are refused. The organization is the part before the
  public ending (the bundled public suffix list; an ending the list does
  not have, such as `localhost`, counts as one part).
- Wildcards go only in the site name, not in the port or the path. A path
  still applies on every site: `*.bus.umich.edu/programs/`.

Code: `url_policy.parse_address_pattern` and `host_matches` (the rules),
`web/start_address.py` (the start, the www. fallback, the scope preview,
and the address shown again for "Scan again"). The report stores the
pattern as `host_pattern` in `config_json`, beside the real start address
in `seed_url`; a continued scan keeps it (`_keep_stored_fixed_settings`).
Tests: `tests/unit/test_address_pattern.py`.

The report is named by its pattern and is a site of its own (decided
2026-12-21). `comparison.site_scope` puts the pattern in place of the start
host, so `*.mheducation.com` started at `mheducation.com` is the site
`https://*.mheducation.com/`. That one key decides the Reports list's row,
the breadcrumb, and which reports Compare reports pairs: a wildcard report
is compared only with reports of the same pattern, never with a scan of one
of its sites, whose other sites' issues would count as new.
`comparison.report_site` reads it from a `scans` row. Each report in the
API carries `address` (the address as typed, which every screen names the
report by) and `site_url` (that key) beside `seed_url` (where it started,
which Scan again and Continue scan use). Tests:
`test_an_address_with_wildcards_is_a_site_of_its_own` in
`tests/unit/test_sites.py` and `tests/unit/test_report_comparison.py`.

## The `axcess` command

`axcess` does what the app window does, through the running server. It never
opens the database. Run it from the repository root with `uv run axcess`. If no
server is running, it starts one in the background, without a window, with
this folder's settings (`make run` has the same), which stops by itself after
30 minutes unused. In the desktop app the same command is built in; see
[the desktop app](../desktop-app.md#the-axcess-command-in-the-installed-app).

| Command | What it does |
| --- | --- |
| `axcess open /scans/12` | Shows a screen in the app window, or in your browser when the server runs without the app. `--link` prints a one-time link instead; `--dev` is for `make frontend-dev` |
| `axcess report list`, `report show 12`, `report delete 12` | The reports, newest first; how one scan ran; delete one |
| `axcess report settings 12`, `report history 12`, `report compare 12 --earlier 9` | The settings its scan used; the counts of each report of its site; what changed since an earlier one |
| `axcess report files 12`, `report export 12 fix-brief --to ~/Desktop`, `page export 12`, `image export 12` | The files a report can be saved as; save one. Without `--to`: the folder you are in. An agent's files go to the Downloads folder. No file is ever replaced |
| `axcess site list` | The sites, with the newest report of each |
| `axcess issue list 12`, `issue show 12 axe:region` | A report's issue types; one with its guidance and pages |
| `axcess occurrence list 12 --criterion 1.4.3` | Occurrences with their numbers |
| `axcess occurrence set-status 40 fixed --reason "…"`, `image set-status 3 reviewing` | Change a status |
| `axcess occurrence set-status-many fixed 40 41 42`, `image set-status-many reviewing 3 4` | Change several statuses at once |
| `axcess occurrence counts 12` | Occurrences by WCAG criterion, level, impact and status |
| `axcess image list 12 --group without-alt-text`, `image show 12 5`, `image check-alt 12 5` | Every image with its alt text (by `image_id`); ask the AI model on this computer about one |
| `axcess image check-all-alt 12`, `image check-all-alt-status 12`, `image check-all-alt-stop 12` | Ask the AI model on this computer about every image that has no suggestion yet; see how far it is; stop it |
| `axcess image picture 12 5`, `occurrence screenshot 12 5 40`, `document picture 12 3` | Save a picture as a file (`--to`). An agent sees it in the answer |
| `axcess image statuses 12`, `image show-text 3` | The images with text, by the number their status has |
| `axcess page list 12`, `page show 12 5`, `page states 12 5`, `page code 12 5 --find "<button"` | The pages; one with its occurrences and images; how it looked after a click; a part of its saved code |
| `axcess page review 12 5 problem --occurrence 40 --title "Grey links"` | Record "Checked by a person", as the page inspector does. The answer gives each problem's number |
| `axcess page review 12 5 repeat --repeat-of 7 --occurrence 41` | Mark a repeat of problem 7. `issue show` lists the confirmed problems of an issue type |
| `axcess document list 12`, `document show 12 3`, `document links 12 3 5`, `document hidden-links 12 3 5`, `document link-states 12 3 5` | The documents pages link to; one with its checks and pages; where and how one page shows it |
| `axcess suggestion status`, `suggestion start 12 40`, `suggestion show 12 1`, `suggestion latest 12 40`, `suggestion stop 12 1`, `suggestion rate 12 1 helpful` | Ask the AI model on this computer for a fix. The answer comes later |
| `axcess manual-check list 12`, `manual-check show 12 1.4.3`, `manual-check set-result 12 1.4.3 pass --reason "…"`, `manual-check add-note 12 1.4.3 "…"` | What a person must test; record what they found |
| `axcess expert-review show 12`, `expert-review update 12 --reviewer "…" --status complete` | Who tested what, and how. Axcess says what is still missing |
| `axcess scan start example.edu --settings-of 12 --max-pages 5` | Start a scan with the settings of a report. What you choose is used instead |
| `axcess scan start example.edu --search-for "Search=parking" --search-button Go` | Use the site's search to find more pages |
| `axcess coverage list --checked-by you-check`, `coverage show 1.4.3`, `coverage found`, `coverage roadmap` | What Axcess checks for each WCAG criterion and what a person must check; which checks found the occurrences |
| `axcess ai status`, `ai models`, `ai download small`, `ai pause-download`, `ai turn on`, `ai start`, `ai graphics-card-only on`, `ai add-my-model FILE`, `ai use-my-model NAME`, `ai remove` | The AI models on this computer, as in Settings, AI features. Only in the desktop app |
| `axcess sign-in open app.example.edu`, `sign-in status`, `sign-in start-scan`, `sign-in reopen-window`, `sign-in cancel`, `sign-in show ID`, `sign-in scan-status 12` | A scan with a sign-in. You sign in yourself, in the window that opens, then start the scan |
| `axcess sign-in open-google`, `sign-in reopen-google` | The second window of such a scan, when it was opened with `--google-sign-in` |
| `axcess scan start example.edu --google-sign-in`, `google-sign-in status`, `google-sign-in start-scan`, `google-sign-in reopen-window`, `google-sign-in cancel`, `google-sign-in show ID` | A scan that checks Google files with your Google sign-in |
| `axcess scan check-address example.edu/docs/`, `scan alfa-ready`, `scan ai-ready`, `scan sign-in-ready` | What a scan would cover, and which checks can be used here |
| `axcess scan start https://www.example.edu/ --max-pages 25`, `scan status`, `scan stop 12`, `scan continue 12` | Start a scan, see how far it is, stop it, continue a report that was cut off, stopped or reached a limit, with new limits for that run |
| `axcess scan skip-bot-checks 12` | Make a scan that waits for a person at a bot check go on without passing it, and not wait at another (since 2026-12-22) |
| `axcess scan waiting`, `scan cancel-waiting 3` | The scans waiting to start after the running one, in order, and cancelling one before it starts. A scan started while another runs waits in line (since 2026-12-19) |
| `axcess mcp` | The same actions as tools for an AI agent. The agent's program starts it. For Claude Code: `claude mcp add axcess -- uv --directory /path/to/axcess run axcess mcp` |

Every command takes `--help`, `--json` and `--server`. Deleting and stopping
ask first; without a terminal, add `--yes`. Exit codes: 0 done, 2 wrong input,
3 Axcess is not running, 4 not found, 5 refused because of the current state,
1 anything else.

Reports made with a sign-in are left out until a person allows them in Settings,
"Command and AI agents" (`src/audit/web/program_access.py`). A new route that
reads reports gets this for free if it opens its connection with `get_conn` and
finds reports through the `scans` table.

To add an action, describe it in `src/audit/actions/catalogue.py` and write its
plain lines in `plain.py`. The command's arguments, options and help come from
its input model. Name every result field that holds text from scanned pages in
`page_text`, and print such text only through `plain.text`. Give the action an
example in the table above: `tests/unit/test_actions.py` types each one.

## Common extension tasks

### Add a new export format

1. Write a renderer in `src/audit/exports/<fmt>_export.py`. The CSV, JSON,
   Jira, and Markdown renderers take the `ExportScan` from
   `collector.collect_scan`; the LSA audit report, the ITS technical review,
   the fix brief and the audit report also need the live connection.
2. Register it in `audit.web.server`: `_EXPORT_RENDERERS`,
   `_EXPORT_MEDIA_TYPES`, and `_EXPORT_EXTENSIONS`.
3. Teach `label_draft_export` in `audit.web.export_readiness` how to mark a
   draft in the new format. Otherwise drafts go out unlabeled.
4. If `axcess report export` should offer it, add its word to `FileWord` and
   `FILE_BY_WORD` in `src/audit/actions/catalogue.py`.
5. Add it to `EXPORT_EXTENSIONS` in `tests/support/export_render.py`.
   `tests/unit/test_export_goldens.py` fails until the test harness renders
   every route format.
6. If the app should offer it, add it to `PANEL_FORMATS` in
   `audit.web.export_options`, `ExportFormat` in `api/types.ts`, its name and
   hint in `lib/terms.ts`, and `FORMATS` in `components/ExportMenu.tsx`. The
   panel offers only files that hold nothing but the problems a person
   confirmed (the developer's decision, 2026-12-21): use
   `audit_report.reviewed_locations`.
7. Record the golden files with `AUDIT_UPDATE_GOLDEN=1` (see
   [Testing](#testing)), review the diff, then run the tests again without it.

### Final exports and the expert evaluation

An export is final, not a [draft](../glossary.md#draft-export), only when the
scan has a completed expert evaluation. The evaluation lives in the
`evaluation_reports` table (migration `0009`), and `src/audit/evaluation.py`
holds its logic.

- `GET /api/scans/{id}/evaluation` reads the record, and
  `PUT /api/scans/{id}/evaluation` updates it for a report. The body
  (`EvaluationUpdate` in `server.py`) holds the target standard and level,
  purpose, included and excluded scope, sample description, reviewer,
  methods note, limitations, and `status` (`draft`, `in_progress`, or
  `completed`).
- Setting `status` to `completed` returns 409 `evaluation_not_ready` with a
  list of blockers until the reviewer, purpose, included scope, methods used,
  and limitations are filled in. Every WCAG A and AA manual check also needs
  an outcome with a rationale, and none may still need follow-up.
- A final export also needs every finding behind a Mostly sure or Not sure
  issue to have a review status of in progress, remediated, accepted risk, or
  false positive (`assess_public_export_readiness` in
  `src/audit/web/export_readiness.py`). If anything is missing, the export
  route returns 409 unless the request adds `?draft=acknowledged`, which
  downloads a labeled draft instead.

No screen in the review app calls these routes today. `api/client.ts` has
`getEvaluation` and `updateEvaluation`, and client functions for the manual
check routes (`GET /api/scans/{id}/manual-checks`,
`PATCH /api/scans/{id}/manual-checks/{sc}`, and
`POST /api/scans/{id}/manual-checks/{sc}/evidence`), but nothing uses them.
So a person does them with `axcess manual-check` and `axcess expert-review`
(see the command table above), or through an AI agent with `axcess mcp`.

The export menu always sends `?draft=acknowledged`, but that flag only matters
while something is missing: once the evaluation is completed with no
blockers, the same menu downloads a final export. `axcess report export` asks
the same route, so its files are labelled the same way.

### Swap the OCR backend

1. Write a module that exposes a picklable function taking
   `(bytes, lang)` and returning an `OcrResult`. `ProcessPoolExecutor` must be
   able to import it, so use a top-level `def`, not a closure.
2. Point `analyzer.ocr.pool.OcrPool` at it by editing the
   `run_in_executor(self._executor, run_tesseract, ...)` call, or make it
   pluggable with an `engine` argument.
3. Make `OcrResult.engine_version` identify your backend and version, so
   cached analyses do not collide.

### Swap the VLM backend

1. Implement the `VlmProvider` protocol from `audit.analyzer.vlm.base`:
   `async def classify(image_bytes, mime, context) -> Classification`.
2. Inject your provider with `run_crawl(conn, config,
   vlm_provider=YourProvider())` in a custom entry point, or wire it through
   `_build_vlm` in `orchestrator.py`.
3. Set `Classification.model_version` and `prompt_version`, so the
   uniqueness of `analyses.model_versions_json` does what you want.

### Tune the image priority formula

Open `src/audit/synthesizer/priority.py`:

- `CLASSIFICATION_WEIGHTS` maps a vision label to a weight.
- `ADEQUACY_WEIGHTS` maps an alt text result to a weight.
- The severity thresholds are in `severity_for`.

`tests/unit/test_priority.py` pins the formula across every label and alt
result. When you change a weight, run the tests and update the expected
numbers in that file.

This formula covers image-of-text findings only. The Priority column in the
Issues table comes from `_priority` in `src/audit/web/issues.py`: an impact
weight (critical 4 down to minor 1) times `log1p` of the number of affected
pages.

### Edit remediation hints

Image-of-text hints live in `src/audit/rules/remediation.yaml`. The first
matching rule wins, so keep the most specific rules at the top and the
wildcard (`classification: "*"`) last. The loader is
`audit.synthesizer.rules.RemediationRules.load()`.

Fix text for other checks lives in the issue cards: a browser check's in
`src/audit/analyzer/<check>/report.yaml`, the others' in
`src/audit/rules/audit_report.yaml`. [Adding a check](adding-a-check.md)
covers those.

### Add a migration

A change to the tables is a pair of SQL files, as
[AGENTS.md](../../AGENTS.md) requires:

```text
src/audit/db/migrations/<number>_<description>.sql
src/audit/db/migrations/<number>_<description>.rollback.sql
```

Take the number after the newest one in that folder. Look at the open pull
requests too, because they may already use it.

A few migrations are one Python file that holds both steps, such as
`0052_strip_start_address_passwords.py`. Use Python only for a repair that
SQL alone cannot do.

Write standard SQLite in both SQL files. A new browser check needs no migration:
`page_a11y_findings.pipeline` takes any name, and `scan_check_counts` holds any
check's counts (`0065_any_check.sql`). SQLite cannot alter a CHECK in place. To
change one, copy how `0065` takes the CHECK out of the table's own text. Building
the column anew writes every row again, and fails while an index or a trigger
names the column.

Apply it with `make migrate`. The Makefile describes `make migrate-rollback`
as rolling back the last migration, so try it on a scratch database rather
than your real one:

```bash
make migrate DB=data/scratch.db
make migrate-rollback DB=data/scratch.db
```

The test fixtures pick up new `.sql` migrations automatically. Each test
session runs every forward `.sql` file, in filename order, into a template
database once. They skip the Python ones, so a Python migration needs a test of
its own.
`tmp_db` copies that template into each test's database with SQLite's backup
API, and tests that open their own connection get the same copy from
`migrate_db`.

### Add a UI page

The review app is the React app; there are no server-rendered pages.

1. Add a JSON endpoint inside `create_app` in `src/audit/web/server.py` (an
   `/api/*` route). Keep the handler thin and put the query in a typed module.
2. Add the response type to `frontend/src/api/types.ts` and a fetch method to
   `frontend/src/api/client.ts`.
3. Create the page component under `frontend/src/routes/` and register it in
   `frontend/src/App.tsx`. Add a sidebar entry in `components/AppShell.tsx` if
   it is a top-level destination.
4. Add an API test in `tests/ui/test_routes.py` (TestClient, fast).
5. Add an axe-core test in `tests/ui/test_accessibility_axe.py`. It drives the
   built app under `/app/`, and any WCAG 2.2 AAA violation fails the suite,
   so run `make frontend-build` first.

## Testing

- **Unit tests** mock the edges, not the core. The priority test runs the real
  formula, and the orchestrator tests run real SQL against a temporary
  database.
- **Integration tests** serve the fixture site from a thread and run real
  crawls against it. The tests that read image text need Tesseract and skip
  themselves without it. The vision model is a stub (`_StubVlm`), so no
  Ollama is needed.
- **UI tests** come in two kinds: TestClient tests for fast route coverage,
  and Playwright tests for accessibility and keyboard behavior. The axe-core
  tests inject the same bundled `axe.min.js` that scans use, so they stay
  offline.
- **Live model tests.** `AUDIT_OLLAMA_LIVE=1` enables the two tests that call
  a real Ollama: one in `tests/integration/test_vlm_pipeline.py` and one in
  `tests/integration/test_semantic_pipeline.py`. Both are skipped by default.
- **Golden files.** Exports and the API contract are pinned under
  `tests/unit/golden/` and `tests/ui/golden/`, including the draft export
  diffs and a fingerprint of each workbook. `AUDIT_UPDATE_GOLDEN=1` rewrites
  them after an intentional change. `tests/unit/test_export_goldens.py` and
  the API contract tests then fail on purpose, so review `git diff`, and run
  the tests again without the variable. Both refuse to rewrite anything when
  `CI` is set.

## Debugging tips

- **"My scan didn't do anything."** Look at the scan's pages:
  `sqlite3 data/audit.db "SELECT url_normalized, final_url, status_code FROM pages WHERE scan_id=<id>"`.
  The start page's status tells you whether you hit a 403 or a bot challenge.
  A failed scan also records `scans.failure_reason`.
- **"Where are the logs?"** The web server writes `data/logs/axcess.log`, and
  every line from a crawl carries its `scan_id`. The command line does not
  write that file.
- **"Why did a check not run?"** Every check that does not run logs one
  `check.not_run` line with a `reason` (`src/audit/check_log.py`):
  `grep 'check.not_run' data/logs/axcess.log | grep 'scan_id=<id>'`. Its
  `scope` says how much was missed: `scan` (logged at scan start, `info`
  when the person turned the check off, `warning` when it was chosen but
  cannot run), `page`, `page_state` (one state a click or a site search
  opened), `image`, or `file` (one linked document, logged once with its
  `reason_code`; `info` for what Axcess skips by design, such as a type it
  does not check). `check.plan` at scan start lists what runs. Sign-in
  scans leave out the page address and keep only the error's type.
- **"The crawler followed too many links."** Check `allow_subdomains` and
  `subdomain_rule` in the scan's settings. With subdomains on, a scan follows
  hosts under its start host (`bus.umich.edu` reaches `*.bus.umich.edu`); no
  `subdomain_rule` means a report from before 2026-12-10, which followed every
  host in the registrable domain (`*.umich.edu`):
  `sqlite3 data/audit.db "SELECT config_json FROM scans WHERE id=<id>"`. The
  whole-host setting is not recorded there, so compare the stored page URLs
  with the start URL's path. Queued jobs outside the scope are dropped when a
  crawl resumes and rejected again when leased, so leftover jobs cannot widen
  a scan. A `host_pattern` there (such as `bus*.umich.edu`) adds every host
  it matches; see "Addresses with wildcards".
- **"OCR is slow."** OCR runs one process per crawler worker
  (`CrawlConfig.workers`), so raise the scan's workers on a computer with
  more cores. Inline SVG text skips OCR, so it costs nothing.
- **"Status changes in the app don't persist."** Look at `finding_history`
  for image findings and `a11y_finding_history` for everything else. A row
  with `actor='user'` and the new status means the database is fine. If there
  is none, the request is failing, and the browser's network panel will show
  the error.
