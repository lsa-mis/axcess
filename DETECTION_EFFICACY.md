# Detection efficacy and evaluation pipeline

Axcess measures detection quality as an evidence system, not as a claim that a
scan proves WCAG conformance. Deterministic engines may produce likely-barrier
findings. Browser probes, OCR/VLM, and semantic analyzers produce review leads
that require an accessibility expert to confirm or reject them.

## What is evaluated

| Dimension | Question | Current gate |
| --- | --- | --- |
| Efficacy | Are surfaced findings and review leads supported by the labeled reference answer? | False-discovery rate below 5% and recall of at least 80%, overall and for every detection layer. |
| Efficiency | Can the local evidence path ingest detector output and build the unified issue view without a major regression? | At least 100 findings stored per second and issue projection below 5 seconds on the reference workload. |
| Scale | Does evidence processing remain usable as the report grows? | Correct row counts at 100, 500, and 1,000 pages, with no more than 3x normalized per-finding slowdown from the smallest to largest workload. |
| Crawl coverage | Does a scan find every page under its starting address, and say which it left out? | On the test site `tests/fixtures/site/coverage`: 100% recall, 0 wrong pages, at most 1.1 page fetches per unique page, every one of the 9 hard cases passing, and exact "not visited" counts. |

The efficacy corpus also requires at least 20 surfaced labels and five negative
controls per layer. These floors prevent a detector from passing by suppressing
everything or by relying on a tiny denominator.

### Metric definitions

- **Precision** is `TP / (TP + FP)`.
- **False-discovery rate (FDR)** is `FP / (TP + FP)`: the share of surfaced
  results that become report noise.
- **False-positive rate (FPR)** is `FP / (FP + TN)`: the statistical rate among
  negative controls. It is reported separately from FDR.
- **Recall** is `TP / (TP + FN)`.
- **Write throughput** is persisted detector observations divided by transaction
  time. Migration/setup time is excluded.
- **Projection latency** is the time required to group the stored evidence into
  the report's unified issue rows.
- **Normalized slowdown** compares seconds per finding at the largest and
  smallest workloads.
- **Crawl recall** is expected pages visited divided by the pages in the test
  site's answer key (`expected.json`).
- **Wrong pages** counts page rows that are not an expected page (out of
  scope, blocked, a search result) or repeat one under a URL variant, plus any
  request for a page that must never be requested (a sign-out link, a page
  robots.txt disallows, an out-of-scope page).
- **Page fetches per unique page** is the requests the test server answered
  for page documents (redirect answers included; robots.txt and sitemap files
  excluded) divided by unique pages found. The report also lists every request
  beyond one per page, and the seconds until 90% of expected pages were
  requested.
- **Honesty** checks the counts a report stores for pages it found but did not
  visit: with the default depth limit of 10, the page 11 clicks deep must be
  counted under the depth limit and the sign-out and robots.txt pages under
  blocked; with a page limit of 8, every page counted under the page limit must
  be a real page on the site.

### Crawl-coverage hard cases

The test site's answer key lists the 9 hard cases from the crawl-coverage
ticket, each scored on its own: a page only in a sitemap (one in the sitemap
robots.txt names, one in `/sitemap.xml`), a page 11 clicks deep, pages reached
only by a button (an `onclick` address and a form that is only a button), an
image-map `<area>` link, URL variants (letter case, a trailing slash, tracking
query text), a redirect, an out-of-scope page, a sign-out link, and a page
robots.txt disallows. The site's server ignores letter case, as many real
servers do, so `/About.html` is a duplicate rather than a broken link.

## Current evidence and limitations

The versioned corpus at
`tests/quality/corpora/detection_precision_v1.json` covers all report-facing
layers: axe, Alfa, behavioral probes, OCR/VLM, and semantic analysis. It records
the pipeline, rule, reference label, and the product disposition for every
sample. The same evaluation keeps model- and probe-backed results in the expert
review lane.

The bundled corpus is synthetic by construction. Its results are regression
evidence, not a real-world accuracy estimate or confidence bound. An external
efficacy claim requires a held-out, representative corpus labeled independently
by at least two accessibility experts, with adjudication, inter-rater agreement,
per-rule denominators, abstentions, and confidence intervals.

### Form error check (WCAG 3.3.1)

The form error check presses each form's submit control in a real browser, so
it is measured on its own, not in the bundled corpus.

**Its metric is the labelled real-page set** (`tests/real_pages/`, run on
request with `make real-pages`, since it visits outside sites; AGENTS.md,
"real pages first"). Each form judged in a full scan with the
public-website defaults, labelled from an outside source or from a person's
look at the screenshots. On 2026-11-05: 37 scored forms on 22 pages, 9 that
fail SC 3.3.1 and 28 that do not; all 9 failed and none of the 28 did
(precision 100%, recall 100%), with 2 more listed as disputed. Small and not
independent: most of these pages were used to find and fix the check's
gaps, labelled by the developer's agent, not by experts, and with 9
failures the false-discovery rate could still be as high as 28% (95%
upper bound). It measures what the check does on real forms; it is not a
validation.

Second, as regression tests only, on pages we wrote:
`tests/integration/test_form_error_identification.py` runs the check on 146
labelled synthetic pages served over HTTP (`form_error_cases.py`, and the
independent batch in `form_error_cases_independent.py`). Its gates, in the
check's own order of priority:

| Gate | Rule |
| --- | --- |
| Safety | No form the check must skip (sign-in, payment, search, destructive, CAPTCHA) is ever pressed. Absolute. |
| Corpus size | At least 20 positive and 5 negative scored cases. |
| Efficacy | False-discovery rate below 5%, then recall of at least 80%. |

On the current code, on these pages we wrote ourselves: precision 100% (no
false positives) and recall 96.2%, over 52 positive and 90 negative scored
cases.
Four of them (`r01` to `r04`) are cut-down copies of real pages the check
first got wrong. Most of these cases were written or
tuned while the check was built; only the independent batch, scored before
any change it led to, is an honest estimate (24 cases: precision 100%, recall
80%). Like the bundled corpus these are regression evidence on synthetic pages,
not a real-world accuracy estimate. The check is on by default for public
scans (the developer's decision, 2026-11-02, after the safety review) but not
yet validated on real forms labelled by experts. By the developer's
decision (2026-11-05), a clear failure is Mostly sure and one with an
undecided sign Not sure (`docs/internal/form-error-check.md`).
On 54 real public pages, checked by hand on 2026-11-04 against screenshots
(not by an expert), the check gave 41 verdicts and none was found wrong.
Three were true failures: both Accessible University "before" pages (a
general "Your form has errors" message that names no field) and one
Foundation Abide example (labels turn red, no text). On 12 more pages that
an outside source says fail 3.3.1, it failed all 4 it could press, passed
the fixed version, and skipped the rest by its safety rules (payment and
password forms) or because nothing could be pressed. Seven failures are
still too few to measure recall on real forms.
The detection-evals workflow runs it in its own job, with a browser.

### Motion check (WCAG 2.2.2)

The motion check measures whether a video plays by itself and looks for a pause
button, both in a real browser, so it is measured on its own too.

**Its metric is the labelled real-page set** (`tests/real_pages/motion_pages.py`,
run on request with `make real-pages`; AGENTS.md, "real pages first"). A scan
opens each page with the checks that run before the motion check, and a
screenshot of each page was looked at. On 2026-12-24, 33 scored videos on 32
sites:

| Videos | Reported as a failure | Not sure | Not reported |
| --- | --- | --- | --- |
| 14 with no way to pause them | 14 | 0 | 0 |
| 6 more with no way to pause them, where the check does not look: 5 in a YouTube or Vimeo frame, 1 further down its page | 0 | 0 | 6 |
| 10 with a working pause button | 0 | 1 | 9: the check found the button |
| 3 more with a working pause button, in a YouTube or Vimeo frame | 0 | 0 | 3: the check did not look |

So precision is 100% (14 of 14). **Recall is 70% (14 of 20) over all the videos
that fail**, and 100% (14 of 14) over the ones that the check looks at. Video in
a YouTube or Vimeo frame is its largest gap.

An outside source says so too for 17 of the 20 failures: the site's own
accessibility statement, an audit, a government register or an expert's article.
The other 3 were only seen in the browser. One firm audited 4 of the 5 in a
frame, so those are not four separate opinions.

**On pages that were new to it, the check did worse. That is its only independent
measure.** 22 of the 38 videos in the set were chosen after the check was built,
by what outside sources say about their pages. Its first answer on each was kept
before anything was changed because of these pages:

- Of the 5 videos with no way to pause them that it looks at, it reported 4. It
  missed the one on ecista.com, which lasts 5.0 seconds and repeats.
- Of all 11 that fail, with those in a frame and further down, it reported 4
  (36%).
- It found 4 of 5 working pause buttons, and said Not sure for the fifth.
- It reported 3 videos on asalaser.com that nobody can see, in the hidden slides
  of a slideshow. So 4 of its 7 reports were right (57%).

The check was then changed for these mistakes, so the table above is no longer
independent of these pages. Only pages that it has not seen yet can show whether
the changes help elsewhere.

Five more videos are listed, not scored. On umdearborn.edu only the mouse reaches
the pause button, and the check says Not sure, as it should. On four other pages
a source says that the video cannot be paused, or not easily, but the page has a
button that works by keyboard: kite-surfers.de, drfz.de, asalaser.com and
agglo-fecampcauxlittoral.fr.

The check was changed a little after these visits, and the pages were not visited
again. On saved copies of the same pages, opened offline, the changed check gives the
same answers, but for gobelins.fr: its video does not play in the copy.

Before that day the check reported every video it looked at as a failure, the 3
with a working button too, and it did not look at a video that a script starts.
It also lost a video at the top of a long page, because the keyboard check, which
runs first, leaves the page scrolled down.

This is a small set. With 14 reports, the false-discovery rate could still be as
high as 19% (95% upper bound). The developer's agent chose and labelled the
pages, not experts. No video in the set has sound.

Second, as regression tests only: `tests/integration/test_pause_control.py` runs
the button finder on 16 cut-down copies of real pages and on 236 pages we wrote.

The efficiency and scale gates exercise the durable local evidence path:
SQLite writes followed by the same unified issue projection used by the report
UI. They do not yet measure network crawling, browser rendering, OCR latency, or
local-model inference. Those measurements require pinned hardware, browser and
model versions, warm/cold-run separation, and representative authorized sites;
mixing them into a shared CI runner would produce misleading thresholds.

The crawl-coverage lane runs the real crawler, but over plain HTTP on one small
local site. It does not render pages in a browser, so it does not count the
second request a default scan makes for each page it also renders (unless
`skip_static_when_rendering` is on), and it finds no address that only a script
builds: those are left to Click-Through. Its 32 pages make the fetch ratio
sensitive to each extra request, which is why the report names every one.

## Running the pipeline

```bash
make detection-evals
```

The command writes machine-readable and human-readable reports to
`artifacts/detection-evals/report.json` and
`artifacts/detection-evals/report.md`. It exits non-zero when any efficacy,
efficiency, scale, crawl-coverage, or integrity gate fails.

The dedicated GitHub Actions workflow runs on relevant pull requests, pushes to
`main`, weekly schedules, and manual dispatches. It publishes both reports as a
workflow artifact and adds the Markdown report to the job summary. A second
job installs Chromium and runs the form error check's measurement
(`uv run pytest tests/integration/test_form_error_identification.py`).

Thresholds and workload sizes live in
`tests/quality/detection_eval_config.json`. Changes to a threshold, workload,
producer, prompt, model, or reference label should be reviewed like a test
contract: explain the reason, preserve prior results when comparisons matter,
and increment the applicable corpus or configuration version.

## Next evaluation increments

1. Add a governed, expert-labeled validation corpus separate from development
   fixtures.
2. Record confidence intervals and calibration by rule, framework, page type,
   language, and protected/public context.
3. Add pinned-runner browser benchmarks for crawl time, render time, probe time,
   peak memory, and evidence bytes per page.
4. Add pinned local-model benchmarks for OCR/VLM and semantic latency, resource
   use, abstention rate, and quality by model version.
5. Track longitudinal results rather than weakening a gate when a regression is
   inconvenient.
