# Axcess architecture

This guide explains how Axcess turns a website into an accessibility report:
which code runs, in what order, where the evidence is stored, and what
connects beyond your computer. It is for people who change Axcess. Which
[report group](../glossary.md#report-groups) each check lands in, and why, is
covered in [Detection pipelines](detection-pipelines.md), so this guide links
there instead of repeating the rules.

## The system at a glance

![Diagram of how a scan flows through Axcess. The crawler visits the website you scan and renders each page in a browser, the checks run on every rendered page, results are stored as evidence in a local database and files, grouped into issues, and shown in the review app and exports. Everything except the website runs on your computer, and local AI models are optional.](../images/diagrams/system-architecture.png)

A scan starts at the crawler, which fetches each page in scope and renders it
in Chromium. The checks run on the [rendered page](../glossary.md#rendered-page),
their results are stored as [evidence](../glossary.md#evidence) in SQLite and a
folder of files, and the review app and exports read that evidence back as
[issue groups](../glossary.md#issue-type).

## Where the code lives

![Diagram of where the code lives: crawler, extractor, analyzer, synthesizer, database, web server and React app, exports, protected scan code, and rule files under src/audit, plus top-level modules such as the command line, settings, blob store, and Alfa runner, and next to it the desktop shell, the site generator, and the test suites.](../images/diagrams/code-map.png)

Scan code lives under `src/audit/`, one package per stage, and the YAML files
that tune the checks live in `src/audit/rules/`. The desktop shell
(`desktop/`), the public site generator (`site/`), and the test suites
(`tests/`) sit beside it. The [developer guide](developer-guide.md#project-layout)
has the file-by-file tree.

| Stage | Package | Main entry point |
| --- | --- | --- |
| Crawl and render | `audit.crawler` | `orchestrator.run_crawl`, `js_fetcher.JsFetcher.fetch` |
| Checks in the browser | `audit.analyzer` (`axe.py`, `markup/`, `keyboard/`, `focus/`, `visual/`, `interaction/`, `responsive/`, `forms/`) | `AxeAnalyzer.run` and each probe's `run` |
| Second rule engine (optional) | `audit.analyzer.alfa_worker` and the Node worker in `src/audit/alfa_runner/worker.mjs` | `AlfaWorker.submit` |
| Image extraction | `audit.extractor` | `pipeline.process_page` |
| OCR and vision model | `audit.analyzer.ocr`, `audit.analyzer.vlm` | `ocr.pool.OcrPool`, `vlm.ollama.OllamaProvider` |
| AI language checks | `audit.analyzer.semantic` | `registry.build_analyzers` |
| Image finding synthesis | `audit.synthesizer` | `findings.synthesize_findings` |
| Storage | `audit.db`, `audit.blob_store` | `repo`, `queue`, `BlobStore` |
| Issue grouping | `audit.web.issues` | `list_issues`, `get_issue_detail` |
| Web server | `audit.web.server` | `create_app` |
| Exports | `audit.exports` | `csv_export`, `json_export`, `jira_export`, `markdown_report`, `lsa_report`, `its_review`, `audit_report`, `fix_brief` |
| Login and protected scans | `audit.protected` | `session.ManualAuthenticationSession` |

`src/audit/mcp_server.py` holds read-only, report-scoped tool functions for a
future conversation feature. It starts no transport, and nothing in `src/`
imports it yet.

## From crawl to report

### Entry points

Every scan goes through `run_crawl` in `src/audit/crawler/orchestrator.py`.
Two callers build its `CrawlConfig`; the `axcess` command and the MCP server
send the web form's request (`axcess scan start`, `src/audit/actions/`):

- **Web form.** `POST /api/scans` in `src/audit/web/server.py` builds the
  config in `scan_settings.build_crawl_config` and runs the crawl as a background task in
  the server process.
- **Login scan.** `POST /api/local-login-scans` builds a browser-only config
  and opens the sign-in browser, and the crawl starts once you confirm you are
  signed in. See [Authenticated scanning](#authenticated-scanning).

The desktop app runs the same web server as a sidecar
(`src/audit/desktop_server.py`), which applies the database migrations before
it accepts requests.

### What run_crawl does

1. Normalizes the seed URL and builds the [scope](../glossary.md#scope): the
   seed's host plus its path prefix, unless the whole host was requested.
2. Creates a scan row, or adopts one to resume (see
   [Resuming an interrupted crawl](#resuming-an-interrupted-crawl)).
3. Reclaims expired job leases, drops queued jobs that fall outside the scope,
   and seeds the queue with the start page, plus the search page when a search
   journey is configured.
4. Builds each check once for the whole crawl. `build_page_checks` makes the
   ones that run in the browser, for public and sign-in scans alike: axe-core,
   Alfa, the click-through check, and the browser checks that the settings turn
   on (`build_checks` in `src/audit/analyzer/page_checks.py`). Then come the lazy Chromium holder and the AI
   language checks.
5. Starts `config.workers` asyncio workers. Each one leases jobs from the
   SQLite queue with a 120 second lease and runs `_process_job`.
6. After the workers finish, runs `synthesize_findings` if the scan completed,
   synthesis is on, and at least one page was fetched. Synthesis covers image
   findings only.
7. Writes the final status, page count, and error count in `_finalize_scan`.

### What happens to each page

`_process_job` handles one URL in this order:

1. **Gatekeeping.** Scope, the blocklist and exclusions, and robots.txt are
   checked again. Skipped pages are counted in memory and logged, not stored.
2. **Fetch.** A plain HTTP fetch, then a render in Chromium. By default
   (`js_eager=True`) every HTML page is rendered. With Fast scan, only
   pages that look like a script-only shell or a bot challenge are rendered.
   `skip_static_when_rendering` (off by default) skips the plain fetch. A
   login scan is browser-only, except when it loads pages without running
   scripts: then the plain fetch goes through the signed-in browser's own
   request client (`AuthenticatedStaticFetcher`), never an anonymous one.
   Where the plain copy is the one used, it is first put into UTF-8
   (`FetchResult.in_utf_8`).
   A page that fails to load is not recorded yet: the connection watch
   (`src/audit/crawler/connection.py`) first checks that the site still
   answers. If it does not, the page goes back to the queue without using a
   try and the workers wait (see "When the connection is lost" below).
3. **Record the page** with `_record_page`. The rendered HTML is stored
   gzipped, up to 2,000,000 uncompressed bytes, unless rendered storage is off.
   For a page put into UTF-8, the bytes that its server sent count.
4. **Images.** `process_page` extracts images, stores them, and runs OCR and
   the vision model.
5. **Rule engines.** axe-core results are persisted, then Alfa's. On a page
   opened in the crawler's browser, Alfa took its snapshot in that tab right
   after axe, and Click-Through and site search added one per page state
   (`AlfaWorker.submit`); the checks run in one Node process for the whole
   scan (`alfa_runner/worker.mjs`) and finish here (`alfa_states.settle`).
   In a sign-in scan the worker runs in private mode (no error text from the
   page in the log) and the snapshot comes from the signed-in tab, so no
   cookie or browser state is handed to Node. A page read without the
   browser gets no Alfa check, as it gets no axe check (since 2026-12-07;
   before then Alfa opened its own browser for it). That separate browser
   (`AlfaAnalyzer`, `alfa_runner/runner.mjs`) was removed the same day: the
   sign-in companion and the desktop start-up check snapshot their own tab
   too, so Alfa runs one way everywhere.
6. **Browser checks.** Each one's results are persisted in the same way
   (`_persist_check`), then the click-through check's. These exist only for
   rendered pages.
7. **AI language checks** run on the page's HTML, which is the rendered DOM
   when the page was rendered. They get no screenshots.
8. **Follow links.** In-scope links from `<a href>`, plus URLs that the
   click-through check and search journeys found, are queued while the depth
   and page limits allow.

### Checks inside the browser, in order

The browser checks run inside `JsFetcher.fetch` (`src/audit/crawler/js_fetcher.py`)
while the page is still open, in a fixed order. The browser checks are the ones
listed in `src/audit/analyzer/page_checks.py`, which gives the reason for each
place. The crawler knows only their one form
(`src/audit/analyzer/browser_check.py`), and a check that fails costs the page
only that check:

1. axe-core, first, because it needs a quiet DOM. Alfa takes its snapshot
   right after.
2. The page code check, which only reads.
3. The keyboard check, which presses Tab and Shift+Tab.
4. The focus check.
5. The visual check, which may take a screenshot for the vision model.
6. The click-through check, which operates controls and runs axe-core and Alfa
   again on each new state. The load-state results are its baseline, so
   nothing is reported twice.
7. The responsive check, after the checks that read the page, because it
   resizes the viewport and injects CSS.
8. Outlined element screenshots for the findings, up to 100 per page.
9. The configured search journey, only on its entry page.
10. The form error check, last, because it loads the page again.

Results travel back on `FetchResult` (`src/audit/crawler/fetcher.py`), whose
`checks` holds each browser check's result by its key. The browser checks run in
the page states that a click opened too, on the part the click opened
(`src/audit/analyzer/state_checks.py`).

## The image-of-text pipeline in detail

This is the original pipeline, and it still works as described here. The
other checks are described in [Detection pipelines](detection-pipelines.md).

### Crawl layer (`audit.crawler`)

- **`url_policy`** gates every link:
  - `normalize(url)` builds the canonical form used as a dedupe key. It keeps
    hash routes such as `#/route` and drops ordinary `#anchors`.
  - `normalize_seed_url(url)` adds a trailing slash to paths that look like
    directories, so `/bicentennial` becomes `/bicentennial/`.
  - `build_scope(seed, whole_host)` and `is_in_scope(url, scope)` check the
    host and the path prefix. `/bicentennial/` does not match
    `/bicentennial-news`.
  - `compare_key(url)` matches pages across scans. It strips the port on
    loopback hosts, so a dev server that changes port does not make every
    finding look new.
  - `is_blocked` and `is_excluded` apply the sign-out and delete blocklist and
    the operator's exclusions.
  - `link_refusal(url, scope)` puts these checks together, and leaves out
    documents too. The app's own scans and the companion of a hosted sign-in
    scan both ask it before they open a link.
- **`robots`** caches robots.txt per origin for an hour. A network error or a
  4xx allows everything, and a 5xx disallows everything. `Crawl-delay` is
  parsed, but nothing calls `crawl_delay()`.
- **`fetcher`**: `StaticFetcher` (httpx) returns every response as a
  `FetchResult`. Only true network errors raise.
- **`js_fetcher`**: on a public scan, `JsFetcher` reuses one Chromium for the
  crawl and gives each page a fresh `BrowserContext` at 1440 by 900. Login
  scans and the protected companion reuse the signed-in context instead, and
  login scans also reuse a fixed pool of tabs. It waits for `load`, then up to
  2.5 seconds for network quiet by default. A page that crashes, or does not
  answer for 10 minutes, is given up (`stuck_page`), so none holds the scan.
- **`render_detect`**: `is_js_only(body)` spots script-only shells, and
  `is_challenge_response(status, body)` spots bot challenges, which need a
  403, 429, or 503 status and a known marker.
- **`rate_limit`**: `HostLimiter` pairs a per-host token bucket with a
  per-host semaphore. On a public scan it paces the plain HTTP fetch, and the
  Chromium render runs outside it. Browser-only login scans render inside it.

### Extract layer (`audit.extractor`)

- **`html_images.extract_image_refs(body, base_url)`** returns every image
  reference from `<img>` and `<picture><source>`, and each `srcset` candidate
  is its own reference. CSS background images are not read. The `alt`
  attribute is kept faithfully: `None` means absent, `""` means marked
  decorative.
- **`svg_text.find_inline_svg_text(body)`** finds inline `<svg>` elements with
  visible `<text>`, ignoring `<title>` and `<desc>`. These are flagged without
  OCR or the vision model, and they have no blob.
- **`downloader.ImageDownloader`** fetches image bytes, capped at 25 MiB, and
  writes them through the content-addressed `BlobStore`.
- **`pipeline.process_page`** is the glue: extract, download (deduplicated by
  content hash), upsert rows, and start OCR. While OCR runs, it records the
  inline SVG text. Then it waits for OCR and runs the vision model on the text
  candidates.
- **`once.OncePerScan`** does that work once for each image in a run of a scan,
  not once for each page that has it. It keeps downloads by address, OCR
  readings by file, and the vision model's answers by file and the text around
  the image. A page that asks while another page is doing the work waits for
  it. A failure is not kept, so the next page tries again. Every page still
  writes its own rows. A page that is stopped or fails ends the reads and
  questions it started, and a page that waited for one does it itself.

### Analyze layer (`audit.analyzer.ocr` and `audit.analyzer.vlm`)

- **`ocr.tesseract.run_tesseract(bytes, lang)`** is a picklable function. It
  uses `image_to_data` for per-word confidences and returns an `OcrResult`
  with the text, mean confidence, word count, and engine version. An image is
  a text candidate at a mean confidence of 60 or more with at least 3 words.
- **`ocr.pool.OcrPool`** runs OCR in a `ProcessPoolExecutor`, one process
  per crawler worker (`CrawlConfig.workers`), so CPU-bound OCR runs beside the
  crawler's network work. Every check follows the scan's workers except the
  local AI ones, which keep their own limits for their memory use.
  `ocr_in_process=True` (`in_process=True` on the pool) exists for
  deterministic tests.
- **`vlm.base.VlmProvider`** is the protocol: `classify(image_bytes, mime,
  context)` returns a `Classification`.
- **`vlm.ollama.OllamaProvider`** talks to Ollama, by default
  `qwen3-vl:2b-instruct` (`AUDIT_VLM_MODEL`). It checks health first, retries
  with backoff, and hashes the prompt into a `prompt_version`. If the health
  check fails, the crawl continues without the vision model.

### Synthesize layer (`audit.synthesizer`)

- **`alt_compare.compare(alt, visible_text)`** normalizes both strings and
  uses a rapidfuzz token-set ratio plus a substring check. It returns
  `missing`, `inadequate` (including `alt=""` on an image with text, or a
  ratio under 55), `partial` (55 to 84), or `adequate`. `worst()` combines
  the results for an image that appears on many pages.
- **`priority.compute_priority_score(...)`** adds a classification weight
  (essential 4, informational 3, logo 1, decorative 1, otherwise 0), an alt
  weight (missing 3, inadequate 2, partial 1, adequate 0), `log1p` of the
  occurrence count, and 1 if the image is above the fold. `severity_for` maps
  8 or more to critical, 5 or more to major, 2 or more to minor, and the rest
  to info. The crawl never sets `above_fold`, so that point is not applied in
  practice.
- **`rules.RemediationRules`** loads `src/audit/rules/remediation.yaml`. The
  first rule whose `(classification, adequacy)` matches wins, and a
  `classification: "*"` fallback covers inline SVG text and images without a
  vision label.
- **`findings.synthesize_findings(scan_id, compare_to=...)`** writes one
  finding per image with SVG text or an OCR text candidate, keyed on
  `(image_id, scan_id)`. With a previous scan to compare against, it records
  `first_seen` and `resolved` rows in `finding_history` through
  `diff.materialize_history`.
- **`diff.compute_diff(current, prev)`** matches on `(content_hash,
  compare_key(url))` and sorts pairs into `new`, `resolved`, `still_open`, and
  `status_changed`. This is the older image-only diff; the report comparison
  in the app is described in [Issue grouping](#issue-grouping-and-report-groups).

## Storage

`data/audit.db` and `data/blobs/` are the source of truth for a report.
Exports and the review app are views of them.

### SQLite database

`audit.db.schema.connect` opens every connection in WAL mode with foreign keys
on and a 5 second busy timeout. The schema lives in
`src/audit/db/migrations/` as numbered forward migrations. Each `.sql` one is
paired with a `.rollback.sql` file; the few written in Python hold both steps.

- `make migrate` applies them with yoyo for a source install.
- The desktop sidecar applies them at startup, under a file lock.
- Tests skip yoyo and run every forward `.sql` file in filename order.

### Main tables

| Migration | Tables | What they hold |
| --- | --- | --- |
| `0001` | `scans`, `pages`, `images`, `page_images`, `analyses`, `findings`, `finding_history`, `jobs` | Reports, fetched pages, unique images and each place they appear, OCR and vision results, image findings and their status history, and the job queue |
| `0002` | `page_a11y_findings` | Every page-scoped result: axe-core, Alfa, the browser checks, and the AI language checks |
| `0009` | `evaluation_reports`, `manual_check_results`, `manual_check_evidence` | Expert evaluation records and manual WCAG decisions, kept apart from the crawl's evidence |
| `0011` | `protected_scans`, `protected_agent_enrollments`, `protected_audit_events`, `protected_artifacts` | Protected companion metadata and encrypted evidence |
| `0019` | `a11y_finding_history` | Status history for `page_a11y_findings` |
| `0025` | `scan_search_runs` | The outcome of each configured search journey |
| `0026` | `scan_interaction_runs` | A per-page ledger of the click-through check |
| `0028` | `page_dom_states` | Markup of click-revealed states that held a new finding |
| `0032` | `occurrence_reviews` | A person's answer about each occurrence in the page inspector, and their issue notes. The answer `not_a_problem` (`0053`) and the status `false_positive` are one fact: `src/audit/occurrence_reviews.py` sets each from the other. A repeat names the confirmed problem it is the same as (`repeat_of`), a confirmed problem can have a `title`, each answer has an ID (`answer_id`), and notes say whether they were last saved with an answer (`notes_with_answer`), so that "Undo answer" never takes back anything newer (all four `0056`). `src/audit/repeat_groups.py` says which occurrences are of one kind, and `src/audit/element_words.py` what an element is called without a title, which is never what somebody typed (`src/audit/typed_text.py`). The page inspector, the LSA audit report and `axcess` all use those |
| `0066` | `page_progress` | What is done on a page that the scan has not finished. Empty when every page is |

Later migrations also add columns. For example, `scans` gained
`axe_pages_scanned` and `axe_violations_total` (`0002`), per-method coverage
counters (`0020`), and `failure_reason` (`0021`), and `pages` gained
`final_url` (`0023`) and `rendered_html` (`0027`).

`images` keeps a file once for every report, by its content. Its
`src_url_canonical` is the address the first scan that saw the file found it
at, which can be on another site. The address to show is the page's own,
`page_images.src_url` (`0054`). Read it through `audit/image_addresses.py`,
which also says what is shown when it is not known.

`scan_check_counts` (`0065`) holds what each browser check counted: `pages`, the
pages it gave an answer on, and what else it counts, such as the forms pressed.
No row means zero. The older count columns on `scans` are no longer read or
written; they stay so that an older Axcess can still open the database.

`page_dom_states.path_labels` names every control clicked to reach a page
state, in order. `page_a11y_findings.revealed_by` holds only the last one.
After two clicks or more, that control is not on the page when it loads. Read
the clicks through `audit/click_paths.py`, which also says what is shown when
the scan did not save the page state.

`scans.config_json` snapshots the crawl settings, including which checks were
on. It does not record model names, the vision prompt, OCR thresholds, or the
AI language criteria.

### The pipeline discriminator

`page_a11y_findings.pipeline` says which check wrote a row. The column takes any
name since `0065`; the code refuses a browser check that is not in `KEYS` in
`src/audit/browser_checks.py`. These are the values:

| Value | Written by | Added in |
| --- | --- | --- |
| `axe` | axe-core, plus its click-through and search results, which carry `revealed_by` | `0003` (the column default) |
| `semantic` | The AI language checks, with `rule_id` set to `semantic:<criterion>` | `0003` |
| `keyboard` | The keyboard trap check | `0004` |
| `responsive` | The reflow, zoom, and text spacing checks | `0005` |
| `focus` | The focus not obscured and positive tabindex checks | `0006` |
| `visual` | The motion, autoplay audio, and meaningful sequence checks | `0007` |
| `alfa` | Siteimprove Alfa, plus its click-through and search results | `0010` |
| `protected_image` | Image-of-text leads from the protected companion | `0012` |
| `forms` | The form error check | `0034` |
| `markup` | The page code check | `0038` |

Two things trip people up:

- `image` is not a database value. It is the issue pipeline for rows from the
  `findings` table.
- The dedupe key is `UNIQUE (page_id, rule_id, target_hash)`, and it ignores
  `pipeline`. A new check must use rule IDs no other check uses, which is why
  the focus check prefixes its IDs.

A new browser check needs no migration. [Adding a check](adding-a-check.md) has
the full recipe.

### Content-addressed blobs

Downloaded images and the PNG element screenshots live in `data/blobs/` at
`<aa>/<sha256>.<ext>`, where `aa` is the first two hex characters of the
hash. `BlobStore` writes to a temporary file and renames it, so a killed
process never leaves a torn file, and storing the same bytes again does
nothing.

- Inline SVG findings have no blob: `blob_path` is NULL and `has_svg_text` is
  1.
- The server serves blobs at `/blobs/{content_hash}`, except blobs referenced
  by a protected scan.
- Deleting a report never deletes blob files, because another report may use
  them.

### When the connection is lost

Added 2026-12-11, after report 25 (bus.umich.edu) lost its Wi-Fi mid-scan
and recorded 508 pages as "could not be loaded" in 7 minutes.

`ConnectionWatch` (`src/audit/crawler/connection.py`), one per crawl on
`_WorkerContext.connection`:

- After a page fails to load and before it is recorded,
  `check_after_failure` opens a TCP connection to the start address's host
  and port. If that fails, it raises `ConnectionLostError`; `_worker` puts the
  job back with `queue.release` (no try used) and drops its row from
  `live_progress`.
- Every worker calls `wait_until_back` before it leases a job. While the
  scan is held, the site is checked once every `CHECK_EVERY_SECONDS` (10),
  by whichever waiter's turn comes first; any waiter can make the check, so
  none depends on another staying alive. When the site answers, the robots.txt reads
  that failed meanwhile are dropped (`RobotsChecker.forget_failed`) and the
  scan goes on.
- It applies only to a public site that has answered once in this scan
  (`_has_loaded_page` covers a continued scan). A local site (private or
  loopback address, `localhost`, `.local`, a name that resolves only to
  private addresses) and a scan whose first page never loaded keep the old
  behaviour.
- The wait is in memory (`live_progress.connection`), like the page checks:
  the progress API's `stage` is `waiting_for_connection` with a
  `connection` object, and scan summaries carry `waiting_for_connection` for
  the "Waiting for connection" badge. The time waited is left out of the
  time estimate.

Downloads a page starts get the same rule through `wait_if_lost`: the
image downloader is wrapped in `RetryingImageDownloader`
(`src/audit/extractor/downloader.py`), which checks only an
`ImageUnreachableError` (no HTTP answer), and the document check
(`LinkedFileTracker._check_one`) checks a `broken_link` or `timed_out`
outcome. If the connection is lost, the download waits and is made again,
robots.txt included. An HTTP error such as 404 is the file's own and is
recorded at once.

### Resuming an interrupted crawl

Every unit of work is a row in `jobs`. A worker leases a job, processes it, and
marks it completed or failed. `queue.reclaim_expired` returns stale leases to
the queue at the start of every crawl, for example after a laptop slept.

A crawl of the same seed URL resumes an existing report when `_ensure_scan`
finds one:

- a `running` row is always adopted;
- an `interrupted` row is adopted only while it still has queued jobs;
- protected reports and reports marked not resumable are never adopted.

Stopping a scan from the app clears its queue, so `_ensure_scan` does not
resume it, and a command-line crawl of that seed starts a new report. The
app's **Start scan** goes through `_prepare_scan_row` in
`src/audit/web/server.py` first. It adopts the newest `running` or
`interrupted` row for the seed that is resumable and not protected, without
checking the queue, and marks it `running`, which `_ensure_scan` then adopts.
So starting a stopped scan's address again from the app continues that
report. This is a known gap between the two paths. Login scans are never
resumable.

#### In the middle of a page

A page's checks can take many minutes, so what is done on a page is written down
as each check ends (`page_progress`, `src/audit/crawler/page_progress.py`). A
second visit to a page that was not finished runs only what is not there. It is a
second try in the same scan after a crashed tab, the scan that carries on after a
quit, or **Continue scan**.

- **A check's result** is kept under the check's name, for a page state with the
  state's fingerprint, and for an AI language check with its criterion. One that
  failed, or got only a part of its answers (`CheckResult.unfinished`,
  `AnalysisContext.unanswered`), is not kept. Neither is one whose tab was lost by
  the time it ended: a check can take the browser's error for its own and give half
  a result as a whole one (`stuck_page.require_tab`).
- **A step's results** (the page itself, the search journey, images, the browser's
  checks, the AI language checks) are put in the report once, in one transaction
  with their mark.
- **A lost tab** is counted against the check it was lost in. After two
  (`MAX_LOSSES`) the check is left out, and logged. After six on one page
  (`MAX_LOSSES_ON_PAGE`) so is every check not done yet, and the page is saved with
  the checks that are.
- **Another page** at the next visit starts from nothing: other elements, ids or
  words, or other check settings. Numbers in the words do not count.

The worker removes a page's rows in the transaction that completes its job. So
rows are left only for pages that are not finished, and **Continue scan** queues
those (`queue_half_checked_pages`). A page that ended with a failed check is
finished: the report counts it as not checked, and it is not visited again.

## Issue grouping and report groups

Nothing is grouped at write time. `issues.list_issues` in
`src/audit/web/issues.py` builds issue groups at read time from two sources:

- `_axe_issue_rows` groups `page_a11y_findings` by `(pipeline, rule_id)`
  through `a11y_queries.grouped_by_rule`. Results a rule engine could not
  decide ("cannot tell") get their own group, never shared with failures.
- `_image_issue_rows` groups image findings by `(classification,
  alt_adequacy)` through `image_findings_queries.grouped_by_remediation`.

| Issue key | Source |
| --- | --- |
| `axe:<rule_id>`, `axe:<rule_id>:cant_tell` | axe-core, including click-through and search results |
| `alfa:<rule_id>:<failed or cant_tell>` | Siteimprove Alfa |
| `semantic:<criterion>` | AI language checks |
| `<pipeline>:<rule_id>` | The page code, keyboard, responsive, focus, form error, visual, and protected image checks |
| `image:<classification>_<adequacy>` | Image-of-text findings |

Each row gets a `review_lane` of `likely_barrier`, `measured`,
`expert_review`, or `informational`, which the Issues table shows as
[Mostly sure](../glossary.md#mostly-sure), [Measured](../glossary.md#measured),
[Not sure](../glossary.md#not-sure), and
[For information](../glossary.md#for-information). By default, rows sort by
group first, then by priority within a group. [Detection pipelines](detection-pipelines.md)
explains which checks land in which group and where to change it.

The API, the LSA audit report, and the audit report all read this one projection. The
[rescan comparison](../glossary.md#rescan-comparison) in
`src/audit/web/comparison.py` compares it between two reports, sorting results
into new, still detected, changed, no longer detected, and cannot compare.

## Web server and review app

`create_app` in `src/audit/web/server.py` builds the FastAPI app:

- JSON routes live under `/api/`.
- `/app/` and every path below it serve the built React app, `/app/assets/`
  and `/app/fonts/` serve its files, and `/` redirects to `/app/`.
- Without `make frontend-build`, `/app/` answers with a 503 notice that the
  frontend bundle is not built.
- `/blobs/{content_hash}` serves stored images and screenshots, and `/health`
  answers uptime checks.

The React app lives in `src/audit/web/frontend/` (Vite, React, and
TypeScript). Pages are in `src/routes/`, and the typed API client is in
`src/api/client.ts` and `src/api/types.ts`. Keep those types in step with the
API responses.

Every request passes one access gate first (`src/audit/web/access.py`,
outermost middleware). Without `AUDIT_ACCESS_TOKEN` it answers only this
computer: a loopback client and a loopback `Host`. With the token set, every
request must carry it. In both cases a changing request whose browser
`Origin` is another site is refused. `/health` is always open, and the
protected APIs keep their own checks. The token is an ingress gate, not user
identity; the [hosting guide](../hosting.md) covers shared use.

## Exports

Exports read the database when you ask for one, through
`GET /api/scans/{id}/export/{fmt}`, which `axcess report export` also asks.

The app's menu offers only the two Excel forms, which list only the
occurrences a person confirmed as problems
(`src/audit/occurrence_reviews.py`), and mention nothing marked not a problem.
The other formats also hold results
nobody has checked, so they left the menu on 2026-12-21. The route still
serves them to scripts and to the skill that reads the fix brief, and
`axcess report export` saves them all but `markdown`.

| Format | Built from | In the app's Export menu | On the command line |
| --- | --- | --- | --- |
| `xlsx` (LSA audit report: the College of LSA's form, filled in) | `issues.list_issues` and the reviews, on a live connection; the Reference sheet from `exports/templates/its_technical_review.xlsx`; small copies of the images with a confirmed problem, from the blob store (none in a redacted copy) | Yes | `lsa-report` |
| `its` (U-M ITS Technical Review template, filled in) | `issues.list_issues` and the reviews, on a live connection, into `exports/templates/its_technical_review.xlsx` | Yes | `its-review` |
| `audit` (audit report, Markdown) | `issues.list_issues` on a live connection | No | `written-report` |
| `brief` (fix brief for a coding agent, Markdown) | `issues.list_issues` on a live connection; always redacted | No | `fix-brief` |
| `csv` (one row per finding) | `collector.collect_scan` | No | `occurrence-list` |
| `json` (full evidence payload) | `collector.collect_scan` | No | `all-data` |
| `jira` (Jira CSV) | `collector.collect_scan` | No | `jira` |
| `markdown` (evidence inventory) | `collector.collect_scan` | No | No |

- **Draft gating.** A final export needs a completed expert evaluation. The
  app's menu always asks for a draft, so its downloads are marked
  [DRAFT](../glossary.md#draft-export) until review is complete. The command
  asks the same route, so its files are marked the same way.
- **Protected reports.** The export route refuses them, for the command too. The protected report page offers a separate redacted summary.
- **Webhook.** `src/audit/exports/webhook.py` can post the JSON payload to
  `AUDIT_WEBHOOK_URL`, but nothing calls it today.

[Reading your report](../reading-your-report.md) describes the exports for the
people who use them.

## Process model: one process, one crawl

Axcess is built for one host and one writer process. SQLite runs in WAL mode,
and `data/audit.db` is a single file on local disk.

- **One active crawl per process.** The web server tracks the running crawl in
  `crawl_state`, in memory, inside `create_app`. A second scan request gets
  HTTP 409, "A scan is already running." Login scans share the same guard.
- **The web server writes too.** Status changes, bulk status updates, manual
  checks and their evidence, expert evaluations, cancels, and deletions all
  write from request handlers. Each request opens its own connection, and
  SQLite serializes the writes, waiting up to the 5 second busy timeout.
- **The crawl runs inside the server.** A scan started from the app is an
  asyncio task in the web server process.
- **The command line uses the server.** `axcess` and `axcess mcp` send
  requests to the server, as the window does, so `crawl_state` keeps one scan
  at a time for all of them. With no server running they start one without a
  window (`src/audit/actions/background.py`), and one data folder has one
  server (`server.lock`, `src/audit/web/launch.py`).
- **Helper processes.** OCR uses a process pool, Alfa runs as a Node child
  process, and Chromium runs as its own processes. They send results back to
  the crawl; only the crawl writes them to the database.

## Authenticated scanning

Axcess has two ways to scan pages behind a sign-in. They share browser code in
`src/audit/protected/` but are separate features.

### Local login scan

![Diagram of a login scan. You choose "Site with a login or 2FA", Axcess opens a visible browser, you sign in directly with the site including any two-factor step, then select "I'm signed in, start scan". Axcess moves the session in memory to its scanning browser, crawls from where you landed, and deletes the temporary browser profile when the scan ends. Login scans need an HTTPS site whose address resolves to a public IP address.](../images/diagrams/login-scan-flow.png)

You sign in yourself in a visible browser, and Axcess scans with that session
without ever seeing your password. This is the [login scan](../glossary.md#sign-in-scan)
that the desktop app offers.

How it works:

1. `POST /api/local-login-scans` opens a visible Chromium with a fresh,
   temporary profile under the system temp folder
   (`axcess-protected-browser`, mode 0700), at the page you typed. This is a
   sign-in in progress, not a scan: it has its own ID, lives only in memory
   (`audit.web.local_sign_in.SignInRegistry`), and creates no `scans` row,
   so Reports shows nothing for it. Only one waits at a time; asking again
   returns the one that waits. It does not take the one-crawl lock, so a
   public scan can run meanwhile.
2. You complete the full sign-in, including any two-factor step. During
   sign-in the browser may reach any public HTTPS host, so identity providers
   and two-factor services work. While the window is open, the session keeps
   a copy of the signed-in state in memory (cookies, local storage,
   IndexedDB and the tab's sessionStorage), refreshed on every page change
   and every 5 seconds. It is never written to disk.
3. If you close the sign-in window before starting, nothing ends: the
   browser and its temporary profile go, and the kept copy stays in memory.
   "Reopen sign-in window" (`POST /api/local-sign-ins/{id}/reopen`) opens a
   new window restored from it, on the last page you were on. Some sites
   tie a sign-in to the exact browser window, so they may ask you to sign in
   again. After 30 minutes with the window closed, Axcess forgets the
   sign-in: it erases the kept copy and records nothing. Reopening restarts
   that clock; while the window is open there is no limit.
4. "I'm signed in, start scan" calls `POST /api/local-sign-ins/{id}/start`.
   That creates the `scans` row, takes the crawl lock and starts the crawl.
   If another scan is running, it is refused and the sign-in is kept.
   "Cancel sign-in" (`POST /api/local-sign-ins/{id}/cancel`) closes the
   window, erases the kept copy and records nothing. Quitting Axcess ends a
   waiting sign-in at once.
5. By default, the session's cookies and storage are copied in memory into a
   new Chromium without a window (the full Chromium, not Playwright's
   stripped-down headless shell: `FULL_CHROMIUM` in
   `src/audit/crawler/scan_browser.py`, which public scans use too), and
   the sign-in window closes; if it was already
   closed, the kept copy is used. With "Scanning browser window" set to
   Shown or Open but minimized, the scan reuses the signed-in tabs instead,
   or a visible window reopened from the kept copy. Open but minimized keeps
   that window minimized for the whole scan, with no default viewport, a
   cover tab in front and new tabs refused in the page
   (`src/audit/crawler/minimized_browser.py`, from Regan Maharjan's
   commit 21bc0e59). A public scan with a window works the same way since
   2026-12-22: one window, one tab per worker, one session shared by its
   pages (`JsFetcher._open_window`, `audit.crawler.tab_pool`). A public scan
   with no window still gives each page a session of its own. Either kind of
   scan, with a window, waits there for a person to pass a bot check
   (`src/audit/crawler/bot_check_pause.py`). In every kind of scan, a tab
   that crashed or stopped answering is closed, so that no check waits on it
   for ever (`src/audit/crawler/stuck_page.py`).
   The scan gets one signed-in tab per worker ("Pages at once (workers)",
   the same field and name as on the public form: 4 by default, at most 8
   here; the interface never says "tabs"). Cookies, local storage and IndexedDB are shared by
   every tab; sessionStorage belongs to one tab, so each tab after the first
   is seeded with an in-memory copy of the first tab's. A copy can go stale
   when the site issues a new token, and its pages then load as the sign-in
   page. Any tab can be the stale one, the first too. So a sign-in page is
   loaded again in every other tab, one after another, before any check runs
   (`audit.crawler.tab_pool`): if one shows the real page, the scan closes
   the other tabs, finishes in that one alone, and writes a note on the
   report ("How this scan ran", `scans.scan_note`); if all show a sign-in
   page, it is recorded as one. A tab that answers with an error proves
   nothing, so the next one is asked. Each of these loads waits for the
   scan's page requests per second (`HostLimiter.pace`). If the site ends
   the whole sign-in, every tab is signed out and the scan reports its
   sign-in pages as it always did.
   A tab is lost when its page crashes or runs a script that never ends. It
   is closed, no new one takes its place, and the scan goes on with the tabs
   that are left. Without the last one the scan ends early, as if its browser
   had closed, and a note on the report says why.
6. The crawl starts where sign-in landed, without a ticket or a token that the
   sign-in left in the address. The scope still comes from the URL you typed.
7. When the scan ends, `session.close()` shuts the browsers and deletes the
   temporary profile.

Rules that are fixed for login scans:

- The request must come from the same computer (loopback, matching origin).
- The start URL must use HTTPS and a DNS name, not an IP address,
  `localhost`, or `.local`, and every request must resolve to a public
  address. Private or loopback hosts are refused.
- The scan itself opens no address with a parameter that can hold a secret, such
  as `token`, `state` or `key`: before or after a `#`, or inside another address, as
  in `?next=/confirm?token=1`. A token in an address can change something. The
  report counts a link to one as blocked, and the form does not take one as the
  search page. If a page puts one in its own address bar, its forms are not checked,
  because that check opens the page again.
- The start URL may have one inside another address, as in `/login?next=...`,
  because you chose it. The sign-in window opens it as you typed it. The scan starts
  without that part.
- A page may load such an address by itself, as in any browser. That ends when
  Axcess first uses the page: presses a key, moves the focus, scrolls or clicks
  (`mark_operated` in `analyzer/interaction/safety.py`). It begins again when
  Axcess opens the next page (`open_page`), and not sooner, because what a click
  sets off can come much later, or on the page that the click led to. One gap is
  left: Chromium does not always ask Axcess about a request that a page sends while
  the browser leaves it.
- The scan cannot be resumed.
- The AI checks, when chosen, run only on a model service on this computer
  (`_local_login_model_endpoint` in `src/audit/web/server.py`).

The checks, robots.txt, and Fast scan are choices, as in a public scan. Only
some defaults differ, such as ignoring robots.txt. The `sign_in` part of
`src/audit/rules/scan_defaults.json` lists them, and a browser check's
`check.json` has its own (`default_signed_in`).

A login scan is an ordinary `scans` row with no `protected_scans` row,
created when the scan starts, not when the sign-in window opens. By
default it stores rendered HTML and element screenshots of signed-in pages in
the normal, unencrypted database and blob folder; "Don't store rendered pages"
turns both off. The server log records each page's title and URL. In a URL it
shows `[redacted]` in place of what can be a secret.

### Protected companion (off by default)

A protected scan is a separate, hosted deployment feature, turned off unless
`AUDIT_PROTECTED_SCANS_ENABLED` is set. It needs a signed identity-aware proxy,
a companion mTLS proxy, a public origin, and a key vault that can destroy each
scan's key. The auditor runs `axcess-companion pair` and `axcess-companion run`
on their own computer.

Only an opaque, redacted issue index comes back to the server, with no URLs,
selectors, screenshots, or raw HTML. Its evidence is encrypted per scan and
kept for 7 days, and `audit protected-maintenance` runs the cleanup.
[Protected scans](protected-scans.md) covers deployment.

## Data and network boundary

![Diagram of what stays on your computer. Reports, stored pages, screenshots, images, and logs stay in local files, and optional Ollama runs locally. Axcess connects to the website you scan and, in the desktop app, to GitHub once per launch to check for updates. Links such as "Rule docs" and "Give feedback" open in your browser only when you click them. It has no account, telemetry, or upload. Files are not encrypted, and deleting a report keeps its image and screenshot files.](../images/diagrams/privacy-boundary.png)

Reports, stored pages, screenshots, images, and logs stay in local files.
Axcess connects to the website you scan, to an optional AI service that
normally runs on your computer, and, in the desktop app, to GitHub to check
for updates when the app window opens. This is what
[local-first](../glossary.md#local-first) means in practice.

### What stays local

- A source install keeps `data/audit.db`, `data/blobs/`, and
  `data/logs/axcess.log` (the web server's log, rotated at 5 MB with 3
  backups). The command line does not write that log file.
- The desktop app points the same settings at a `data` folder inside its
  user-data folder.
- Nothing is encrypted for public or login scans. Only protected companion
  artifacts are encrypted.

### What connects beyond your computer

| Destination | When | Code |
| --- | --- | --- |
| The website you scan | Every scan: the plain HTTP fetch, the Chromium render, and, for a page read without the browser, Alfa's separate capture. A render also loads the page's own subresources from whatever hosts it names, such as CDNs. A scan whose start address is public loads no private address: the HTTP client and the browser's pages ask one rule, and Chromium refuses what a page loads. A private start address may load from any private address except link-local ones. Two gaps are listed in `crawler/scan_browser.py`. Only the click-through check's guard blocks cross-origin requests, and only while it operates controls. | `protected/egress.py` (`ScanAddressRule`), `crawler/scan_browser.py`, `crawler/fetcher.py`, `crawler/js_fetcher.py`, `analyzer/alfa.py`, `analyzer/interaction/safety.py` |
| The website you scan, from the page inspector | Opening a stored page: the capture gets the page's URL as `<base href>`, so the reviewer's browser loads that site's fonts and images live. Its stylesheets load live too, unless the scan saved the copy's CSS (`saved_copy_styles`, served by `/api/scans/{id}/pages/{page}/saved-styles.css`), which newer scans do. Its scripts never run. With no stored capture, the server renders the page again in a throwaway browser. | `frontend/src/routes/Inspector.tsx`, `web/page_inspector.py` |
| The website you scan, while a scan waits for it | Only after a page, image or document download got no answer, and every 10 seconds while the scan waits: a TCP connection to the start address's host and port, closed at once without sending anything. No other service is asked whether the internet is up. | `crawler/connection.py` |
| Sign-in and two-factor services | Login scans only, while you sign in | `protected/session.py`, `protected/egress.py` |
| Ollama, if you use it | The vision model, the visual reading-order check, the AI language checks, and one model-list request when the New scan form opens. The default address is `http://localhost:11434` (`AUDIT_OLLAMA_BASE_URL`). Axcess never pulls a model. | `config.py`, `web/server.py` |
| `api.github.com`, desktop app only | The update check, each time the app window opens (on macOS, also when the Dock icon reopens a closed window), until a newer release has been offered. It is skipped when the app runs unpackaged in development and when `AXCESS_DISABLE_UPDATE_CHECK=1`, and nothing downloads without a click. | `desktop/src/updates.cjs`, `desktop/src/main.cjs` |

Public scans do not check that the Ollama address is on your computer; login
scans do. Paths in the table are relative to `src/audit/` unless they start
with `desktop/`.

Apart from stored pages opened in the page inspector (see the table), the
review app's own interface makes no third-party requests. Its fonts are
vendored in `src/audit/web/frontend/public/fonts/` and served from
`/app/fonts/`, never from a CDN. The comment at the top of
`src/audit/web/frontend/src/fonts.css` relies on this promise, but its wording
is out of date: it cites `docs/architecture.md` and says the only runtime
network call is to the site being audited, which the table above corrects.
Update that comment the next time you change `fonts.css`, and keep both in
step if you add any external asset.

### Working offline

These downloads happen once, at setup:

- Python packages through `uv sync`, pinned by `uv.lock`.
- Chromium through `playwright install chromium`.
- The Alfa runner's pinned npm packages, if you run `make alfa-install`.
- Ollama models, if you pull them yourself.

Nothing else is installed at scan time. axe-core 4.10.2 is bundled at
`src/audit/web/static/axe.min.js`, the public suffix list comes from
tldextract's bundled snapshot, and the Alfa runner fetches no packages.

The review app asks its server even while the browser says that the computer is
offline, because that server is on the same computer. `networkMode` in
`src/audit/web/frontend/src/main.tsx` says why a hosted Axcess is the exception.
