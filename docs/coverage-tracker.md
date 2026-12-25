# Axcess coverage and feature tracker

> Last reconciled: **2026-11-13** against the shipped code, WCAG matrix,
> semantic registry, migrations, desktop package, and release workflow.

Axcess targets **WCAG 2.2 Level A and AA** for report coverage. It is an
evidence workbench for expert review, not a conformance-certification engine.
A criterion being listed as automated, partially automated, or AI-assisted
does not mean a scan proves that the page or site conforms.

## Sources of truth

Coverage information has three deliberately separate sources:

| Source | What it controls |
|---|---|
| [`wcag_coverage.yaml`](../src/audit/rules/wcag_coverage.yaml) | The authoritative classification and manual-test guidance for all 55 WCAG 2.2 A/AA success criteria. |
| [`coverage_matrix.py`](../src/audit/coverage_matrix.py) | Validates the YAML and calculates the totals used by reports and API/UI summaries. |
| [`coverage_status.py`](../src/audit/web/coverage_status.py) | The shipped-pipeline and roadmap inventory shown on `/app/tracking`. |

This document is the human-readable reconciliation of those sources. Update
the YAML or structured tracker first when implementation changes, then update
this document. Scan-specific method coverage remains authoritative in the
scan's stored configuration and counters: selected, completed, skipped, and
unavailable are different states.

## Current WCAG 2.2 A/AA coverage

| Scope | Total | Automated | Partly automated | AI-assisted | Manual only | Any Axcess contribution |
|---|---:|---:|---:|---:|---:|---:|
| Level A | 31 | 2 | 12 | 4 | 13 | 18 |
| Level AA | 24 | 3 | 5 | 2 | 14 | 10 |
| **A + AA** | **55** | **5** | **17** | **6** | **27** | **28** |

The 28-criterion figure means that at least one Axcess layer contributes
evidence. It does **not** mean 28 criteria can be fully decided without an
expert. Every matrix row includes a residual manual check.

### Classification rules

- **Automated:** deterministic checks cover defined machine-testable
  conditions with high confidence; applicability and remaining states still
  receive expert review.
- **Partly automated:** a deterministic layer catches mechanical failures,
  but substantial states, exceptions, or meaning require manual testing.
- **AI-assisted:** a local model creates a review lead. It is never treated as
  a conformance verdict.
- **Manual only:** Axcess currently has no detector for the criterion; the
  report gives the auditor a manual procedure instead.

### Automated criteria (5)

- 1.4.4 Resize Text
- 1.4.10 Reflow
- 1.4.12 Text Spacing
- 2.4.2 Page Titled
- 3.1.1 Language of Page

### AI-assisted criteria (6)

| Criterion | Contribution | Required expert check |
|---|---|---|
| 1.2.1 Audio-only and Video-only (Prerecorded) | Semantic review looks for a reachable transcript near an `<audio>` element. | Confirm transcript accuracy/equivalence and test video-only content manually. |
| 1.3.2 Meaningful Sequence | Visual review compares a screenshot with DOM/source order. | Confirm reading and interaction order; below-fold and subtle layouts remain manual. |
| 1.4.5 Images of Text | OCR plus a local vision model identifies likely images of text. | Confirm the classification and permitted exceptions. |
| 2.4.4 Link Purpose (In Context) | axe checks names; semantic review judges link text with surrounding context. | Confirm ambiguous/context-dependent calls. |
| 2.4.6 Headings and Labels | axe checks structural/name failures; semantic review judges heading descriptiveness. | Confirm heading calls and review label descriptiveness manually. |
| 3.3.2 Labels or Instructions | axe checks programmatic labels; semantic review judges instruction sufficiency. | Confirm sufficiency and test real form states/submissions. |

### Partly automated criteria (17)

1.1.1, 1.2.2, 1.3.1, 1.3.5, 1.4.1, 1.4.2, 1.4.3, 2.1.1,
2.1.2, 2.2.1, 2.2.2, 2.4.1, 2.4.3, 2.4.11, 2.5.8, 3.1.2,
and 4.1.2.

1.2.2 and 2.2.1 are low-confidence: axe-core catches only a `<video>`
with no captions track and a timed `<meta http-equiv="refresh">`.

See the matrix for the exact automated condition and residual manual test for
each criterion. In particular, a keyboard-trap lead is intentionally
conservative: Axcess requires repeated bidirectional exit failure on the same
observable element and suppresses ordinary focus wrapping, small cycles,
modal containment, and opaque iframe/closed-shadow focus. Every lead still
requires manual reproduction.

### Manual-only criteria (27)

1.2.3, 1.2.4, 1.2.5, 1.3.3, 1.3.4, 1.4.11, 1.4.13, 2.1.4, 2.3.1,
2.4.5, 2.4.7, 2.5.1, 2.5.2, 2.5.3, 2.5.4, 2.5.7, 3.2.1, 3.2.2,
3.2.3, 3.2.4, 3.2.6, 3.3.1, 3.3.3, 3.3.4, 3.3.7, 3.3.8, and 4.1.3.

For 2.4.7, 2.5.3 and 4.1.3, axe-core 4.10.2 has no rule that Axcess
runs: it has none tagged 2.4.7 or 4.1.3, and its 2.5.3 rule
(`label-content-name-mismatch`) is experimental, which tag-filtered runs
skip. Siteimprove Alfa may add evidence for these when selected, but the
matrix does not count engine overlap.

## Detection and evidence layers

| Layer | Stored source/pipeline | What it checks | Availability and limitation |
|---|---|---|---|
| Browser rendering | scan coverage counters | Executes JavaScript and exposes the live DOM for interaction checks. | A rendered page is not itself an accessibility pass. |
| axe-core 4.10.2 | `axe` | Deterministic rendered-DOM rules at the selected WCAG level. | High-confidence rule evidence, but it covers only machine-testable conditions. |
| Siteimprove Alfa | `alfa` | An independent ACT-rule evaluation with failed and cannot-tell outcomes. | Select axe, Alfa, or both. Alfa evidence is stored separately and does not inflate matrix counts simply because two engines overlap. |
| Click-through [DOM states](./glossary.md#page-state) | `axe` rows with `revealed_by`; per-page ledger in `scan_interaction_runs` | Opens menus, tabs, dialogs, and other controls on each rendered page, then re-runs axe-core on each new state a click reveals. The other browser checks run there too, on the part the click opened (rows with `revealed_by` in their own pipelines). | On by default; needs axe-core and browser rendering. Bounded per page (100 clicks, 20 per repeated control shape, depth 5, 120 seconds) and never operates controls named for destructive actions. Hover-only content, gestures, and states with no DOM change remain manual. |
| Keyboard probe | `keyboard` | Tab/Shift+Tab exit evidence and Escape behavior for likely traps. | Conservative review leads; full keyboard operability is manual. |
| Responsive and zoom probe | `responsive` | 320 CSS-pixel reflow, approximately 200% text zoom, and text-spacing overrides. | Geometry identifies likely clipping/loss; an expert determines user impact. |
| Focus probe | `focus` | Positive `tabindex` and focus obscured by fixed/sticky overlays. | Full focus order and interaction-created overlays remain manual. |
| Visual probe | `visual` | Meaningful sequence through local vision analysis; measured autoplay/moving-content leads. | Model-dependent 1.3.2 results require confirmation; media coverage remains partial. |
| Image analysis | `image` | Image discovery, Tesseract OCR, and local VLM classification. | OCR/VLM results are evidence, not a legal conclusion. |
| Semantic review | `semantic` | Registered analyzers for 1.2.1, 2.4.4, 2.4.6, and 3.3.2. | Requires a local AI service: the desktop app's private AI service, or an Ollama or llama.cpp server that the administrator configures. Unsupported configured criteria are skipped and logged. |

The default public scan renders every page in a browser and runs axe-core as
its rule engine. Under Advanced settings you can:

- choose axe-core, Siteimprove Alfa, or both as the rule engine (Alfa must be
  installed);
- use **Fast scan**, with any rule engine: axe-core and Alfa
  each check only the pages the scan opens in the browser (pages that need
  scripts to show their content), and every page read as plain HTML is
  listed as not checked, with the reason;
- choose where the scanning browser is: hidden (the default), shown, or open
  but minimized;
- turn the image and click-through layers on or off.

Every report shows the number of pages or images actually checked, not merely
that a feature was selected.

## Authenticated-site coverage

Axcess supports two manual sign-in models without collecting credentials:

- **[Sign-in scan](./glossary.md#sign-in-scan)** (the **Site with a sign-in or
  two-step sign-in (2FA)** tab). The browser window opens on the Axcess
  computer, and the signed-in session is held only in memory.
- **Managed protected scan:** an identity-gated, scan-bound companion model
  with stricter scope, retention, encryption, and permission controls.

Authentication secrets, OTPs, passkeys, cookies, and reusable browser state
must not enter reports or ordinary application storage. Successfully crawling
after sign-in does not test or pass WCAG 3.3.8 Accessible Authentication; the
login and MFA experience remains a manual-only criterion.

## Reporting and review status

Shipped reporting behavior includes:

- issue types (one row each) and occurrences (each place one appears)
  labeled separately;
- source layer, confidence, WCAG criterion, affected users, exact location,
  evidence, remediation, and verification guidance;
- scan-scoped page-evidence links with scan/page relationship validation;
- manual evaluation records and evidence that persist separately from
  immutable scan evidence;
- Markdown, JSON/CSV, Jira-oriented, and structured XLSX outputs;
- clickable workbook links and source-layer columns;
- final-export readiness that requires expert disposition, with an explicit
  acknowledged draft path;
- status-filtered report projections so false positives and other
  occurrences with a final status do not inflate open counts or locations.

The versioned detector-quality corpus enforces a false-discovery-rate gate,
but that measured corpus result is not a universal real-world false-positive
guarantee. The product must continue to present automated and model-assisted
outputs as evidence requiring proportionate expert review.

## Desktop distribution status

Preview desktop builds are published from `main` as GitHub releases for Apple
Silicon macOS and Windows x64. A push to `main` that changes app code starts
the build, and a maintainer can also start it by hand. Each package includes
the React frontend, frozen FastAPI/Python backend, Playwright Chromium,
axe-core, Siteimprove Alfa and its Node dependencies, Tesseract plus English
OCR data, migrations, rule files, and the Excel report engine.

On both platforms, the packaging gate executes these components from inside
the finished app:

- Python backend and database migrations;
- React assets;
- Chromium rendering;
- axe-core injection;
- Alfa browser evaluation through Electron's embedded Node runtime;
- Tesseract OCR with English data;
- Excel workbook generation.

The current DMG is ad-hoc signed and is **not Apple-notarized**, so macOS
warns on first launch that it could not verify the app. The Windows installer
is not code-signed, so Windows warns on first launch too. The
[get-started page](https://lsa-mis.github.io/axcess/get-started/) walks
through approving both.

Production distribution still requires a Developer ID Application
certificate, hardened runtime, Apple notarization, and a stapled ticket on
macOS, and code signing on Windows. Intel macOS and Linux builds are not
currently published.

Optional AI models are not bundled or downloaded silently. The desktop app
includes the AI program (llama.cpp) and downloads the AI models only after the
person chooses a size in **Settings > AI features**. It runs them in its own
private AI service, sandboxed with no internet access. Web and server installs
use an Ollama or llama.cpp server that the administrator runs, on the same
computer by default.

## Next coverage priorities

| Priority | Gap | Intended approach | Status |
|---|---|---|---|
| 1 | 3.2.3 Consistent Navigation | Post-crawl cross-page structure/embedding comparison. | Planned |
| 1 | 3.2.4 Consistent Identification | Cross-page component identity and accessible-name comparison. | Planned |
| 1 | 3.2.6 Consistent Help | Cross-page help-location/order comparison. | Planned |
| 2 | 1.2.2 prerecorded captions | Media extraction plus ASR/caption comparison with strict privacy controls. | Planned |
| 2 | 1.4.11 Non-text Contrast | Component/focus-indicator contrast measurement with exception handling. | Planned |
| 2 | 1.4.13 Content on Hover or Focus | Trigger/dismiss/hover/persistence browser probe. | Planned |
| 2 | 2.3.1 Three Flashes | Time-based video/screenshot luminance analysis. | Planned |
| 3 | Form errors and stateful criteria | Safe, explicitly authorized interaction fixtures and manual evidence workflow. | Planned |
| Release | Warning-free macOS distribution | Developer ID signing, hardened runtime, notarization, and stapling. | Blocked on Apple credentials |
| Release | Additional desktop platforms | Bundle and verify equivalent OCR/browser runtimes on each OS. | Planned |

## How to verify this tracker

```bash
# Validate the 55-row matrix and print live totals.
uv run python -c 'from audit.coverage_matrix import summary; print(summary())'

# Verify registered semantic criteria.
uv run python -c 'from audit.analyzer.semantic.registry import supported_criteria; print(supported_criteria())'

# Enforce the labeled detector-quality corpus.
make quality-gate

# Run project and desktop checks.
make lint
make typecheck
uv run pytest tests/unit
make desktop-test
```

Implementation map:

| Claim | Where to confirm |
|---|---|
| Criterion classifications and manual procedures | `src/audit/rules/wcag_coverage.yaml` |
| Matrix validation and totals | `src/audit/coverage_matrix.py` |
| Shipped feature and roadmap inventory | `src/audit/web/coverage_status.py` |
| Semantic analyzers | `src/audit/analyzer/semantic/registry.py` and `analyzers/` |
| axe and Alfa integration | `src/audit/analyzer/axe.py`, `src/audit/analyzer/alfa.py`, `src/audit/alfa_runner/` |
| Browser checks | Listed in `src/audit/browser_checks.py`; each is a folder in `src/audit/analyzer/`: `keyboard/`, `responsive/`, `focus/`, `visual/`, `forms/` and `markup/` |
| Click-through DOM states | `src/audit/analyzer/interaction/`, migrations `0026_interaction_runs.sql` and `0028_page_dom_states.sql` |
| Durable method counters | `scan_check_counts` (migration `0059_any_check.sql`) for the browser checks, `0020_method_coverage.sql` for the others, and `audit.web.server._methods_used` |
| Desktop dependency gate | `src/audit/desktop_server.py` and `desktop/scripts/verify-packaged.cjs` |
| False-discovery-rate corpus | `tests/quality/corpora/detection_precision_v1.json` |
