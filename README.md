<div align="center">

# Axcess

**A free accessibility scanner that runs on your computer, including on pages
behind a sign-in.**

</div>

- [Website](https://lsa-mis.github.io/axcess/)
- [Get started](https://lsa-mis.github.io/axcess/get-started/)
- [What Axcess checks](https://lsa-mis.github.io/axcess/coverage/)
- [Glossary](./docs/glossary.md)
- [Documentation](./docs/README.md)

Axcess scans a website you are authorized to test, keeps the
[evidence](./docs/glossary.md#evidence) on your computer, and helps you decide
what to fix first. It is built by LSA Technology Services at the University of
Michigan for accessibility analysts and testers, web editors and app owners,
and the developers who fix what it finds.

> [!IMPORTANT]
> Axcess finds evidence for a person to review. It does not prove
> [WCAG](./docs/glossary.md#wcag) [conformance](./docs/glossary.md#conformance)
> or legal compliance, and it does not replace
> [manual testing](./docs/glossary.md#manual-testing).

## What makes it different

- **[Scans behind a sign-in](./docs/glossary.md#sign-in-scan).** You sign in
  yourself in a normal browser window, including single sign-on (one shared
  sign-in page for many sites) and two-factor steps. Axcess never sees your
  password and saves no reusable login.
- **Opens what visitors open.** It clicks through menus, tabs, and dialogs,
  tests what appears, and tells you which button revealed each problem.
- **Checks that [rule engines](./docs/glossary.md#rule-engine) rarely automate.**
  [Reflow](./docs/glossary.md#reflow) at phone width, text cut off at [200% zoom](./docs/glossary.md#resize-text)
  or with wider [text spacing](./docs/glossary.md#text-spacing), [keyboard traps](./docs/glossary.md#keyboard-trap),
  and [text inside images](./docs/glossary.md#image-of-text).
- **Honest about certainty.** Every result is marked
  [Mostly sure](./docs/glossary.md#mostly-sure), [Not sure](./docs/glossary.md#not-sure),
  or [For information](./docs/glossary.md#for-information), so you know what to fix
  now and what a person should confirm first.
- **[Local-first](./docs/glossary.md#local-first).** Your reports,
  screenshots, and decisions stay on your computer.

We use and like Siteimprove and axe DevTools, and Axcess is meant to fill gaps
rather than replace them. See
[how Axcess compares with Siteimprove and axe DevTools](https://lsa-mis.github.io/axcess/coverage/#compare).

## Get started

Download the desktop preview:

- [The newest release](https://github.com/lsa-mis/axcess/releases/latest), with one file for each system:
  `Axcess-<version>-Mac-Apple-Silicon.dmg` (macOS, Apple Silicon),
  `Axcess-<version>-Windows-Installer.exe` (Windows 10 or 11, 64-bit),
  `Axcess-<version>-Windows-Portable.zip` (Windows, without installing) and
  `Axcess-<version>-Linux.AppImage` (64-bit Linux)

The preview does not yet carry the signatures macOS and Windows look for
(notarization and code signing), so they warn you the first time. Follow the
[first-launch steps on the Get started page](https://lsa-mis.github.io/axcess/get-started/#first-launch),
then run a small scan. Optional [AI checks](./docs/glossary.md#local-ai-model)
need AI models that the app downloads only when you choose a size in
**Settings > AI features**. They run on your computer, in a private AI service
with no internet access. Everything else works without AI. Release notes and
earlier builds are on the
[releases page](https://github.com/lsa-mis/axcess/releases).

## Read your report

![Diagram of the four report groups in the How sure column. Mostly sure holds rule failures from axe-core and Siteimprove Alfa, including axe-core failures found after clicking or after a configured search, clear form errors, where a field is marked in error with no text that says what is wrong, fields named only by their placeholder text, and labels tied to no field; confirm them on the page, fix, and rescan. Measured holds what the browser measured with no AI: keyboard traps, sideways scrolling at phone width (reflow), a changed Tab order, and video, moving text, and sound with no way to stop them; check it on the page before you report it. Not sure holds text cut off when zoomed or spaced out, focus hidden behind a bar, form errors and pause buttons that are unclear, text in images whose alt text is missing or does not match, text that looks like a heading, AI checks, and axe-core and Alfa "cannot tell" results; a person tests and records a decision. For information holds images whose alt text already matches, titles that repeat the visible text, and older records kept for history; no action is needed.](./docs/images/diagrams/report-groups.png)

Terms in the diagram: [alt text](./docs/glossary.md#alt-text), [configured search](./docs/glossary.md#configured-search),
[keyboard trap](./docs/glossary.md#keyboard-trap), [reflow](./docs/glossary.md#reflow),
[motion checks](./docs/glossary.md#motion-check), and Alfa ["cannot tell"](./docs/glossary.md#siteimprove-alfa).

Every result lands in one of four groups. Start with Mostly sure issues, check
Measured ones on the page, test and decide on Not sure items, and leave For
information records alone.
[Reading your Axcess report](./docs/reading-your-report.md) walks through every
screen, column, and export, including how to find a problem in your code and
fix it.

## Documentation

| I want to... | Read |
| --- | --- |
| Look up a term | [Glossary](./docs/glossary.md) |
| Know what Axcess checks and what I still test by hand | [What Axcess checks](https://lsa-mis.github.io/axcess/coverage/) |
| Find a problem and fix it | [Reading your Axcess report](./docs/reading-your-report.md) |
| Install and run a first scan | [Get started](https://lsa-mis.github.io/axcess/get-started/) |
| Understand what stays on my computer | [Privacy and trust](https://lsa-mis.github.io/axcess/privacy/) |
| Fix a scan that went wrong | [Troubleshooting](./docs/troubleshooting.md) |
| Share Axcess with a small team | [Hosting](./docs/hosting.md) |
| Contribute or maintain Axcess | [Contributing guide](./CONTRIBUTING.md) and [internal docs](./docs/internal/README.md) |

The [documentation hub](./docs/README.md) lists everything.

## Run from source

For developers and IT staff on macOS, Linux, or Windows with WSL (Windows
Subsystem for Linux). You need Python 3.11 or newer,
[uv](https://docs.astral.sh/uv/), Node.js 22.22 or newer, and
[Tesseract](./docs/glossary.md#ocr), which reads text in images.

```bash
git clone https://github.com/lsa-mis/axcess.git
cd axcess
make setup            # Python dependencies and Chromium, the browser Axcess drives
make migrate          # local database
make alfa-install     # optional second rule engine
make frontend-build   # build the review app
make run              # prints a link; open it in your browser
```

The link works once, for 10 minutes. Your browser then stays let in until
Axcess stops. To open it again, run `uv run axcess open` in a second terminal.

To [crawl](./docs/glossary.md#crawl) a site from the command line, run
`uv run axcess scan start https://www.example.edu/ --max-pages 25`, then
`uv run axcess --help` for every action. If Axcess is not running, the command
starts it in the background. In the desktop app, turn on **Settings > Command
and AI agents > The axcess command in your terminal** to type `axcess`
anywhere. The [contributing guide](./CONTRIBUTING.md) covers quality checks
and how to propose changes.

### Desktop builds and releases (for developers)

Two GitHub Actions workflows build the desktop app:

- **Desktop test build** runs by itself on merges and on pull requests that
  change the desktop app. It makes the download files for you to try, as
  workflow artifacts, and **never publishes a release**.
- **Desktop preview release** runs **only when someone starts it by hand** on
  `main` (Actions tab, then **Run workflow**). It builds the same files and
  publishes the release that installed apps are offered.

The steps are in [Releases](./docs/internal/releases.md#ship-a-release).

## Use Axcess from a coding agent

The [`skills/`](./skills/README.md) folder holds skills for chat-based coding
agents. The first one, `axcess-scan`, installs or starts Axcess on your
computer, asks for the scan settings in conversation, and runs the same scan
the New scan form would, for a public website or a site with a sign-in. You
still sign in yourself, in a browser window, and nothing starts until you say
yes. The second, `axcess-report`, answers questions about a report in the
words of the Issues page: what to fix first, why an issue type is a problem,
which pages have it, and what the scan did not check.

Read [Before you use a skill](./skills/README.md#before-you-use-a-skill)
first. Axcess's own AI stays on your computer, but what a skill shows in chat
goes to the AI service that runs your agent.

## License

[MIT](./LICENSE). Built for evidence-led accessibility work at the University
of Michigan. Axcess is not an official U-M conformance certification service.
