# Security review

What Axcess is built from, what in it has a known security problem, and what
to upgrade next.

**Last checked:** 24 December 2026, after the upgrades of that day (d7197a38 and
4d8a2c7f). That covers the packages of the app and its scan browser. The rest is
from 23 December. **Next check:** January 2027. A GitHub issue opens each month
as the reminder.

The lock files decide which versions Axcess uses. The versions below are a
copy from those dates, made again at each review.

- [Open items](#open-items): what to fix, most urgent first
- [What is checked automatically](#what-is-checked-automatically), and what is not
- [Each month](#each-month): the steps
- [In the app](#in-the-app): every package and program that reaches a person's computer
- [Build and test tools](#build-and-test-tools)
- [Packages that other packages bring in](#packages-that-other-packages-bring-in)
- [Review log](#review-log)

## Open items

Critical, high and moderate are the ratings in the published advisories. When
an item is done, take it out of this list and add it to the
[log](#review-log). Keep the other numbers as they are.

### For people who use Axcess

| # | What | Why it matters | What fixes it |
| --- | --- | --- | --- |
| 2 | Published app: version 0.2.14 | It was built before the upgrades that are now on `main`. Its scan browser, Chromium 145 from January 2026, opens every site Axcess scans, without Chromium's sandbox. Nine flaws that are used in real attacks are fixed only in later versions. Six of them let a web page run its own code, and with the sandbox off that code can do what the person using Axcess can. Another, in Brotli, may let it do so too. The same Brotli is in the Node.js inside its Playwright (1.58.0), which downloads pages, images and documents. 14 of its Python packages have known problems, some rated critical (in Pillow 12.2.0, anyio 4.13.0 and certifi 2026.2.25). So do its Electron (43.4.0) and React Router (8.3.0). It also lacks Axcess's own fixes for H1, H2, H3 and M6 of the [December review](#from-the-december-2026-review), and for the passwords in M5. | Version 0.2.15. Once it is published, this item is done, except for the sandbox. That stays open as finding H4 of the December review. |
| 3 | Electron 43 | Its security fixes stop on 5 January 2027, when Electron 46 comes out. | Electron 45.7.0, supported until 27 April 2027. |
| 4 | `soupsieve` 2.10, on Python 3.11.0 to 3.11.4 | Three problems, two of them rated high. Only people who run Axcess from source on those Python versions get it. CI uses Python 3.13, so its check passes. | `requires-python = ">=3.11.5"` in `pyproject.toml`, then `uv lock`. |
| 5 | Scan skill: installs Axcess from 1 December 2026 | That version has the old scan browser and packages of item 2. | Move `PINNED_COMMIT` to a commit of `main` that has the upgrades, d7197a38 or later (AGENTS.md, "Agent skills", rule 7). |
| 6 | `semver` 7.7.4, in the Windows updater | One problem rated moderate: a crafted version range makes it very slow. It reads only Axcess's own releases. | `electron-updater` has the fix only in a test version, 7.0.0-alpha.17. Until then, set `semver` to 7.8.6 in `overrides` in `desktop/package.json`. |
| 7 | Pillow 13.0.0 | One problem rated moderate, with no fix yet. It is in ImageMath, which Axcess does not use. | Wait for a fixed Pillow, then take the skip out of `ci.yml`. |

The nine flaws in item 2 are CVE-2026-2441, CVE-2026-3909, CVE-2026-3910,
CVE-2026-5281, CVE-2026-11645, CVE-2026-85046, CVE-2026-87491,
CVE-2026-111497 and CVE-2026-125350, from the US cybersecurity agency's
[list of flaws used in attacks](https://www.cisa.gov/known-exploited-vulnerabilities-catalog).
That list names 3909, 5281 and 111497 under Skia, Dawn and Brotli, which are
parts of Chromium. Brotli, which unpacks what a site sends, is a part of
Node.js too.

### For people who build Axcess

| # | What | Why it matters | What fixes it |
| --- | --- | --- | --- |
| 8 | Vite 5.4.21, the review app's development server | One problem rated critical: anyone who can reach the server can run code on the computer. It listens only on this computer, but `vite.config.ts` also lets a Cloudflare tunnel through. `cross-spawn`, a package behind the build tools, has one rated critical too, on Windows. | Vite 8.4.2. Until then, open no tunnel to `make frontend-dev`. `npm audit fix` for `cross-spawn`. |
| 9 | Desktop build tools | They unpack downloads on the computers that make the installers. `tar` has 22 problems rated high, and `overrides` in `desktop/package.json` holds it at 7.5.22. `extract-zip` has two rated high. `cross-spawn` has one rated critical, on Windows. `setuptools` 84.0.0 has one rated low. | Set `tar` to 8.1.6 and check that the Mac, Windows and Linux installers still build, because electron-builder asks for version 7. Electron Forge 8.0.1 for `extract-zip`. `npm audit fix` for `cross-spawn`. `uv lock --upgrade-package setuptools`. |
| 10 | Public site tools (`site/`) | One package rated critical (Vite 8.3.2) and five rated high. They run while the site is built. The site itself is plain files. | Upgrade Astro and Starlight, then `npm audit fix`. npm names Astro 7.5.3 as the version that clears the rest. |
| 11 | `tracker/` | Three packages rated critical and nine rated high. No guide or build step uses this folder, and it last changed in June 2026. | Decide: delete the folder, or upgrade it. |
| 12 | GitHub Actions | They are named by tag, and a tag can be moved to other code. The release workflow can publish installers. One is behind: `astral-sh/setup-uv`. | Name each by its commit, and upgrade that one. |
| 13 | `jinja2` and `aiofiles` | No code uses them. Each package is one more to keep safe. | Remove both from `pyproject.toml`, with `types-aiofiles`. |
| 14 | Dependabot's security alerts | They are turned off, so GitHub tells no one when a package Axcess uses gets a known problem. Only people who can change the repository would see them. | A repository admin turns on "Dependabot alerts" in the repository's settings. |

### From the December 2026 review

The OWASP review of 3 December 2026 looked at Axcess's own code. Its findings
and their status are in
[the command and agents plan](command-line-and-agents-plan.md#security-fixes-high-first-the-developer-2026-12-04).
The scan browser's missing sandbox is its finding H4, still open. The package
upgrades are its finding H5.

## What is checked automatically

| Check | When | What it misses |
| --- | --- | --- |
| Dependabot opens upgrade pull requests ([`dependabot.yml`](../../.github/dependabot.yml)) | Every week | `site/` and `tracker/`. Its security alerts are turned off (item 14). |
| "Known advisories in locked packages" in CI ([`ci.yml`](../../.github/workflows/ci.yml)) | Every pull request, every push to `main`, and every night | `site/`, `tracker/`, PyInstaller, the npm build tools except Electron, npm problems rated moderate or low, and packages that only another Python version installs |
| Only this review | Every month | Flaws in Chromium, the Node.js inside Playwright, Tesseract, llama.cpp, the AI models and the copy of axe-core. No tool here reports them. |

## Each month

On the 1st,
[a workflow](../../.github/workflows/security-review-reminder.yml) opens an
issue as the reminder. If the last one is still open, it adds a comment there
instead.

1. **See what is behind.**

   ```bash
   uv tree --frozen --outdated --depth 1
   ```

   ```bash
   for d in src/audit/web/frontend desktop src/audit/alfa_runner site tracker; do echo "== $d"; (cd "$d" && npm outdated); done
   ```

2. **See what has a known problem.** The first command is CI's, with
   PyInstaller added and nothing skipped.

   ```bash
   uv export --frozen --no-hashes --no-emit-project --all-extras --all-groups -o /tmp/axcess-packages.txt && uvx pip-audit==2.9.0 --strict --no-deps --disable-pip -r /tmp/axcess-packages.txt
   ```

   ```bash
   for d in src/audit/web/frontend desktop src/audit/alfa_runner site tracker; do echo "== $d"; (cd "$d" && npm audit --package-lock-only); done
   ```

   `pip-audit` looks only at what your own Python version would install. This
   lists the packages locked in two versions, to look up by hand in
   [OSV](https://osv.dev/list?ecosystem=PyPI):

   ```bash
   grep '^name = ' uv.lock | sort | uniq -d
   ```

3. **Check what no tool watches.**

   | What | Where to see ours | Compare it with |
   | --- | --- | --- |
   | Chromium | `uv run playwright install --dry-run chromium` | [Chrome's current version](https://chromiumdash.appspot.com/releases?platform=Mac), and "Google" in the [list of flaws used in attacks](https://www.cisa.gov/known-exploited-vulnerabilities-catalog). Parts of Chromium, such as Skia and Brotli, are listed under their own names. |
   | Node.js, inside Playwright | `.venv/lib/python3.13/site-packages/playwright/driver/node -p process.versions` | [Node.js's security releases](https://nodejs.org/en/blog/vulnerability). Its parts, such as Brotli, are in the list of flaws used in attacks under their own names. |
   | Electron | `desktop/package.json` | [Electron's support dates](https://releases.electronjs.org/schedule) |
   | Tesseract | The "Bundle Tesseract OCR" step in the log of the last desktop release | [Tesseract's releases](https://github.com/tesseract-ocr/tesseract/releases) |
   | llama.cpp | `src/audit/ai/catalog.json` | [llama.cpp's advisories](https://github.com/ggml-org/llama.cpp/security/advisories) |
   | axe-core | The first line of `src/audit/web/static/axe.min.js` | [axe-core's releases](https://github.com/dequelabs/axe-core/releases) |
   | Node.js 22 | `.github/workflows/` | Its security fixes stop on 30 April 2027 |
   | Python 3.13 | `.github/workflows/` | Its security fixes stop in October 2029 |

4. **Upgrade.** Take the newest version that has been out for two weeks, as
   the upgrades so far did. That leaves time for a tampered release to be
   found. Do not wait when a flaw is already used in attacks.

   - Python: `uv lock --upgrade-package NAME==VERSION`.
   - npm: change the version in the folder's `package.json`, then run
     `npm install` there. In `desktop/`, add `--allow-git=all`.
   - A package that another one brings in: `npm update NAME`.
   - Alfa: after any change, also run `npm dedupe --package-lock-only` in
     `src/audit/alfa_runner/`. With two copies of a package, Alfa misses problems
     and does not say so. A unit test checks this.

   Then run the checks in AGENTS.md, "Verification", and merge.

5. **Update this file**: the date, the open items, the tables and the log.

6. **[Publish a desktop release](releases.md#ship-a-release).** Upgrades reach
   people only with a release.

## In the app

"Upgrade to" is the newest version that had been out for two weeks on 23
December 2026. "Major" means the first number changes, so expect to change
code too.

### Python packages that read what a scanned site sends

Upgrade these first. A page, image or document made to attack Axcess reaches
them.

| Package | Used for | Version | Upgrade to |
| --- | --- | --- | --- |
| `playwright` | Drives the scan browser, and decides its Chromium version | 1.66.1 | Up to date |
| `httpx` | Downloads pages, images and documents | 0.29.0 | Up to date |
| `selectolax` | Reads page code (HTML) | 1.0.2 | Up to date |
| `beautifulsoup4` | Reads the page code of one occurrence, for AI suggestions | 4.15.0 | Up to date |
| `pillow` | Opens images | 13.0.0 | Up to date |
| `pytesseract` | Hands images to Tesseract, which reads the text in them | 0.3.13 | Up to date |
| `pypdf` | Checks PDFs | 7.4.2 | Up to date |
| `pypdfium2` | Draws the first page of a PDF | 5.15.2 | Up to date |
| `python-docx` | Checks Word files | 1.2.0 | Up to date |
| `python-pptx` | Checks PowerPoint files | 1.0.2 | Up to date |
| `defusedxml` | Reads sitemaps | 0.7.1 | Up to date |
| `tldextract` | Finds the domain in a web address | 5.4.0 | Up to date |
| `rapidfuzz` | Compares alt text with the text in an image | 3.14.5 | 3.14.7 |

### Other Python packages

| Package | Used for | Version | Upgrade to |
| --- | --- | --- | --- |
| `fastapi` | The app's server | 0.168.3 | Up to date |
| `uvicorn` | Runs the server | 0.58.0 | Up to date |
| `pydantic` | Checks the data the server takes in and sends out | 2.14.4 | Up to date |
| `pydantic-settings` | Reads Axcess's settings | 2.16.4 | Up to date |
| `mcp` | `axcess mcp`, the server for AI agents | 2.4.0 | Up to date |
| `python-multipart` | `mcp` needs it. No Axcess code reads a form upload | 0.0.37 | Up to date |
| `typer` | The `axcess` and `audit` commands | 0.29.5 | Up to date |
| `rich` | Formats what the `audit` command prints | 15.0.0 | Up to date |
| `structlog` | Writes the logs | 25.5.0 | 26.1.0 (major) |
| `yoyo-migrations` | Updates the database when Axcess is upgraded | 9.0.0 | Up to date |
| `pyyaml` | Reads Axcess's own rule files | 6.0.5 | Up to date |
| `openpyxl` | Writes the Excel exports | 3.1.5 | Up to date |
| `cryptography` | Encrypts the evidence of protected scans | 50.0.0 | 51.0.1 (major) |
| `jinja2` | Nothing (item 13) | 3.1.6 | Up to date |
| `aiofiles` | Nothing (item 13) | 25.1.0 | Up to date |

### Review app

In `src/audit/web/frontend/`.

| Package | Used for | Version | Upgrade to |
| --- | --- | --- | --- |
| `react` | The interface | 19.3.1 | Up to date |
| `react-dom` | The interface | 19.3.1 | Up to date |
| `react-router` | Moves between screens | 8.5.5 | Up to date |
| `@tanstack/react-query` | Loads data from the server | 5.108.9 | Up to date |
| `@tanstack/react-virtual` | Shows long lists | 3.15.4 | Up to date |
| `lucide-react` | Icons | 0.468.0 | 1.89.0 (major) |
| `clsx` | Combines style names | 2.1.1 | Up to date |
| `tailwind-merge` | Combines style names | 2.6.1 | 3.7.3 (major) |

### Desktop app

In `desktop/`.

| Package | Used for | Version | Upgrade to |
| --- | --- | --- | --- |
| `electron` | The app window. Alfa runs in its Node.js (item 3) | 43.9.2 | 45.7.0 (major) |
| `electron-updater` | Updates the Windows app | 6.8.11 | 6.8.12 |

### Alfa

In `src/audit/alfa_runner/`.

| Package | Used for | Version | Upgrade to |
| --- | --- | --- | --- |
| `@siteimprove/alfa-act`, `-json`, `-refinement`, `-rules`, `-wcag` | The Alfa checks | 0.121.0 | Up to date |
| `@siteimprove/alfa-playwright` | Gives Alfa the page from the scan browser | 0.84.5 | Up to date |
| `playwright` | Connects Alfa to the scan browser | 1.66.1 | Up to date |

### Programs and files outside the lock files

| What | Version | What sets it | Newest |
| --- | --- | --- | --- |
| Chromium, the scan browser | 161.0.8219.4 | The Python `playwright` package | Up to date |
| Node.js, inside Playwright | 26.15.1 | The Python `playwright` package | Up to date |
| Python | 3.13.17 on Mac and Windows, 3.13.18 on Linux | The newest 3.13 when the installer is built | 3.13.18 |
| Tesseract, which reads text in images | 5.5.5 on Mac, 5.5.3 on Windows, 4.1.1 on Linux | Homebrew, Chocolatey and Ubuntu 22.04 when the installer is built | 5.5.6 |
| Tesseract's English language data | `tessdata_fast` 4.1.0 on Windows | `desktop/scripts/bundle-tesseract-windows.ps1`, checked by SHA-256. On Mac and Linux, it comes from the same place as Tesseract. | Up to date |
| llama.cpp, the AI program | b12284 | `src/audit/ai/catalog.json`, checked by SHA-256 | 1.2.0. None of its published advisories affects b12284. |
| AI models: Ternary Bonsai 2, in 4B, 9B and 27B | Fixed revisions | `src/audit/ai/catalog.json`, checked by SHA-256 | Not checked. Downloaded only when a person sets up AI. |
| axe-core | 4.10.2 | A copy in `src/audit/web/static/axe.min.js` | 4.14.1. No known problem in ours. A new one changes what scans find, and needs `node scripts/build_axe_rule_catalog.mjs`. |
| Fonts: Atkinson Hyperlegible Next and Mono, Comfortaa | Copies | `src/audit/web/frontend/public/fonts/` | Not checked. They hold no program code. |

The Python and Tesseract versions are those in release 0.2.14.

People who run Axcess from source also use their own Node.js, Tesseract and
Ollama or llama.cpp. `make fetch-models` downloads two Ollama models by name,
with no fixed version. On Linux, the private AI service uses the system's
`bwrap` (bubblewrap).

## Build and test tools

These run on developers' computers and on GitHub's, not on the computers of
people who install Axcess.

| Where | Package | Version | Upgrade to |
| --- | --- | --- | --- |
| Python tests and checks | `mypy` | 1.20.2 | 2.4.1 (major) |
| Python tests and checks | `pytest` | 9.2.0 | Up to date |
| Python tests and checks | `pytest-asyncio` | 1.5.0 | Up to date |
| Python tests and checks | `pytest-cov` | 7.1.0 | Up to date |
| Python tests and checks | `respx` | 0.23.1 | Up to date |
| Python tests and checks | `ruff` | 0.17.8 | Up to date |
| Python tests and checks | `types-aiofiles` | 25.1.0.20260409 | 25.1.0.20261107 |
| Python tests and checks | `types-beautifulsoup4` | 4.12.0.20250516 | Up to date |
| Python tests and checks | `types-defusedxml` | 0.7.0.20260408 | 0.7.0.20260504 |
| Python tests and checks | `types-pyyaml` | 6.0.12.20260408 | 6.0.12.20261206 |
| Desktop build | `pyinstaller` (its start-up program ships) | 6.22.3 | Up to date |
| Python build | `hatchling` | None set: the newest on the day | Set a version in `pyproject.toml` |
| CI | `pip-audit` | 2.9.0 | 2.10.1 |
| Review app | `@eslint/js` | 9.39.4 | 10.0.1 (major) |
| Review app | `@types/react` | 19.3.4 | Up to date |
| Review app | `@types/react-dom` | 19.3.0 | Up to date |
| Review app | `@vitejs/plugin-react` | 4.7.0 | 6.3.1 (major) |
| Review app | `autoprefixer` | 10.7.1 | Up to date |
| Review app | `eslint` | 9.39.4 | 10.16.0 (major) |
| Review app | `eslint-plugin-jsx-a11y` | 6.10.2 | Up to date |
| Review app | `eslint-plugin-react` | 7.37.5 | Up to date |
| Review app | `eslint-plugin-react-hooks` | 5.2.0 | 7.1.1 (major) |
| Review app | `globals` | 15.15.0 | 17.15.0 (major) |
| Review app | `postcss` | 8.5.35 | Up to date |
| Review app | `tailwindcss` | 3.4.19 | 4.3.5 (major) |
| Review app | `typescript` | 5.9.3 | 7.0.2 (major) |
| Review app | `typescript-eslint` | 8.76.0 | Up to date |
| Review app | `vite` | 5.4.21 | 8.4.2 (major) |
| Desktop build | `@electron-forge/cli`, `maker-deb`, `maker-rpm`, `maker-zip`, `plugin-fuses` | 7.11.2 | 8.0.1 (major) |
| Desktop build | `@electron/fuses` | 1.8.0 | 2.1.3 (major) |
| Desktop build | `electron-builder` | 26.18.0 | 26.18.1 |
| Desktop build, set in `overrides` | `tar` | 7.5.22 | 8.1.6 (major) |
| Desktop build, set in `overrides` | `tmp` | 0.2.7 | Up to date |
| Desktop build, set in `overrides` | `yauzl` | 3.4.0 | Up to date |
| Desktop build | Axe.Windows, which checks the installer | 2.4.2 | Up to date |
| Public site | `@astrojs/starlight` | 0.42.5 | 0.43.2 |
| Public site | `astro` | 7.3.5 | 7.4.14 |
| Public site | `@astrojs/check` | 0.9.10 | 0.9.12 |
| Public site | `typescript` | 6.0.3 | 7.0.2 (major) |
| `tracker/` | `react` | 18.3.1 | 19.3.1 (major) |
| `tracker/` | `react-dom` | 18.3.1 | 19.3.1 (major) |
| `tracker/` | `react-router-dom` | 6.30.4 | 7.18.7 (major) |
| `tracker/` | `@testing-library/dom` | 10.4.1 | 10.4.2 |
| `tracker/` | `@testing-library/react` | 16.3.2 | 16.3.3 |
| `tracker/` | `@testing-library/user-event` | 14.6.1 | 14.6.14 |
| `tracker/` | `@types/react` | 18.3.31 | 19.3.3 (major) |
| `tracker/` | `@types/react-dom` | 18.3.7 | 19.3.0 (major) |
| `tracker/` | `@vitejs/plugin-react` | 4.7.0 | 6.3.1 (major) |
| `tracker/` | `autoprefixer` | 10.5.0 | 10.7.1 |
| `tracker/` | `jsdom` | 25.0.1 | 31.0.1 (major) |
| `tracker/` | `postcss` | 8.5.15 | 8.5.34 |
| `tracker/` | `tailwindcss` | 3.4.19 | 4.3.5 (major) |
| `tracker/` | `typescript` | 5.9.3 | 7.0.2 (major) |
| `tracker/` | `vite` | 5.4.21 | 8.4.2 (major) |
| `tracker/` | `vitest` | 2.1.9 | 5.1.2 (major) |

### GitHub Actions

| Action | In use | Newest |
| --- | --- | --- |
| `actions/checkout` | v7 | v7 |
| `actions/setup-node` | v7 | v7 |
| `actions/upload-artifact` | v7 | v7 |
| `actions/download-artifact` | v8 | v8 |
| `actions/configure-pages` | v6 | v6 |
| `actions/upload-pages-artifact` | v5 | v5 |
| `actions/deploy-pages` | v5 | v5 |
| `astral-sh/setup-uv` | v7 | v10 |

## Packages that other packages bring in

Every one in the app is named here, and every Python one. The npm build tools,
`site/` and `tracker/` bring in about 1,700 more.
`npm ls --all --package-lock-only` lists them in each folder.

**Review app (5):** `@remix-run/route-pattern` 0.22.1, `@tanstack/query-core` 5.108.9, `@tanstack/virtual-core` 3.22.2, `cookie-es` 3.1.1, `scheduler` 0.28.0

**Desktop app (15):** `argparse` 2.0.1, `builder-util-runtime` 9.7.0, `debug` 4.4.3, `fs-extra` 10.1.0, `graceful-fs` 4.2.11, `js-yaml` 4.3.2, `jsonfile` 6.2.1, `lazy-val` 1.0.5, `lodash.escaperegexp` 4.1.2, `lodash.isequal` 4.5.0, `ms` 2.1.3, `sax` 1.6.1, `semver` 7.7.4, `tiny-typed-emitter` 2.1.0, `universalify` 2.0.1

**Alfa (68):** 65 more `@siteimprove/alfa-` packages, all 0.121.0,
and `@types/sarif` 2.1.7, `colorjs.io` 0.7.1, `playwright-core` 1.66.1

**Python (57):** some are installed on one system only.

| Package | Version | Brought in by |
| --- | --- | --- |
| `annotated-doc` | 0.0.4 | `fastapi`, `typer` |
| `annotated-types` | 0.7.0 | `pydantic` |
| `anyio` | 4.14.2, and 4.16.0 on Python 3.15 | `fastapi`, `httpx`, `httpx2`, `mcp`, `sse-starlette`, `starlette`, `watchfiles` |
| `attrs` | 26.1.0 | `jsonschema`, `referencing` |
| `certifi` | 2026.11.20 | `httpcore`, `httpx`, `requests` |
| `cffi` | 2.1.1 | `cryptography` |
| `charset-normalizer` | 3.4.7 | `requests` |
| `click` | 8.3.2 | `uvicorn` |
| `colorama` | 0.4.6 | `click`, `typer` |
| `et-xmlfile` | 2.0.0 | `openpyxl` |
| `filelock` | 4.3.3 | `tldextract` |
| `greenlet` | 3.4.0 | `playwright` |
| `h11` | 0.16.0 | `httpcore`, `httpcore2`, `uvicorn` |
| `h2` | 4.4.1 | `httpx` |
| `hpack` | 4.2.0 | `h2` |
| `httpcore` | 1.0.9 | `httpx` |
| `httpcore2` | 2.18.1 | `httpx2` |
| `httptools` | 0.9.0 | `uvicorn` |
| `httpx2` | 2.18.1 | `mcp` |
| `httpx2-jsfetch` | 1.0 | `httpx2` |
| `hyperframe` | 6.1.0 | `h2` |
| `idna` | 3.21 | `anyio`, `httpx`, `httpx2`, `requests`, `tldextract` |
| `importlib-metadata` | 9.0.0 | `yoyo-migrations` |
| `jsonschema` | 4.26.0 | `mcp` |
| `jsonschema-specifications` | 2025.9.1 | `jsonschema` |
| `lxml` | 6.1.3 | `python-docx`, `python-pptx` |
| `markdown-it-py` | 4.0.0 | `rich` |
| `markupsafe` | 3.0.3 | `jinja2` |
| `mcp-types` | 2.4.0 | `mcp` |
| `mdurl` | 0.1.2 | `markdown-it-py` |
| `opentelemetry-api` | 1.46.1 | `fastapi`, `mcp` |
| `packaging` | 26.1 | `pytesseract` |
| `pycparser` | 3.0 | `cffi` |
| `pydantic-core` | 2.50.5 | `pydantic` |
| `pygments` | 2.20.0 | `rich` |
| `pyjwt` | 2.15.1 | `mcp` |
| `python-dotenv` | 1.2.2 | `pydantic-settings`, `uvicorn` |
| `pywin32` | 312 | `mcp` |
| `referencing` | 0.37.0 | `jsonschema`, `jsonschema-specifications` |
| `requests` | 2.33.1 | `requests-file`, `tldextract` |
| `requests-file` | 3.0.1 | `tldextract` |
| `rpds-py` | 2026.9.1 | `jsonschema`, `referencing` |
| `shellingham` | 1.5.4 | `typer` |
| `soupsieve` | 4.1.3, and 2.10 on Python before 3.11.5 (item 4) | `beautifulsoup4` |
| `sqlparse` | 0.6.1 | `yoyo-migrations` |
| `sse-starlette` | 3.7.1 | `mcp` |
| `starlette` | 1.10.0 | `fastapi`, `mcp`, `sse-starlette` |
| `tabulate` | 0.10.0 | `yoyo-migrations` |
| `truststore` | 0.10.5 | `httpcore2`, `httpx2` |
| `typing-extensions` | 4.16.0 | 15 packages |
| `typing-inspection` | 0.4.5 | `fastapi`, `mcp`, `pydantic`, `pydantic-settings` |
| `urllib3` | 2.8.0 | `requests` |
| `uvloop` | 0.22.1 | `uvicorn` |
| `watchfiles` | 1.1.1 | `uvicorn` |
| `websockets` | 16.0 | `uvicorn` |
| `xlsxwriter` | 3.3.1 | `python-pptx` |
| `zipp` | 3.23.1 | `importlib-metadata` |

**Python, for tests and builds only (15):** `altgraph` 0.17.5, `coverage` 7.13.5, `iniconfig` 2.3.0, `librt` 0.9.0, `macholib` 1.16.4, `mypy-extensions` 1.1.0, `pathspec` 1.0.4, `pefile` 2024.8.26, `pluggy` 1.6.0, `pyinstaller-hooks-contrib` 2026.11, `pywin32-ctypes` 0.2.3, `setuptools` 84.0.0 (item 9), `tomli` 2.4.1, `types-html5lib` 1.1.11.20260408, `types-webencodings` 0.5.0.20260408

## Review log

| Date | What was checked | What changed |
| --- | --- | --- |
| 24 December 2026 | `selectolax` only | Upgraded from 0.4.7 to 1.0.2, a major version. It dropped the engine Axcess used, so pages are now read in one place, `src/audit/html_tree.py`. |
| 24 December 2026 | The scan browser, the Node.js inside Playwright, every Python package, and every npm package in the app | The old Chromium of item 1 is gone from `main`: Playwright 1.66.1 brings Chromium 161 and Node.js 26.15.1. The missing sandbox stays open as finding H4. 13 other Python packages were upgraded with Playwright (d7197a38). Eight of the 14 versions had been out for less than two weeks. The developer chose not to wait. Then the npm packages and the GitHub Actions of the weekly updates, `httpx` and `uvicorn` (4d8a2c7f). Among those, `react-router`, the two `@tanstack` packages, `uvicorn` and Alfa's `playwright` had been out for less than two weeks. The check of 23 December had missed a flaw used in attacks, CVE-2026-111497 in Brotli. It is now in item 2. |
| 23 December 2026 | Every package in the six lock files, against the OSV and npm advisory lists. The programs outside them, by hand. | This file started. The same day, on `manual-review-pills`: seven packages upgraded (f2bbc8a9), and Electron (baf73b86). |
| 4 December 2026 | Finding H5 of the OWASP review | Seven packages upgraded, among them Pillow and Starlette. The CI check and Dependabot's settings added (da7c1130). |
