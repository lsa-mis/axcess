# Axcess skills

This folder holds skills that let a chat-based coding agent work Axcess for you. A skill is a set of instructions and scripts the agent follows. You say what you want in plain words; the agent asks what it needs, runs the scripts, and tells you the result.

Two skills are built: `axcess-scan` runs a scan, and `axcess-report` answers questions about a report. The rest are planned and listed below.

## Before you use a skill

Read these four facts first. They do not change from skill to skill.

- **Chat is not local.** Axcess's own AI runs on your computer and uploads nothing. An agent's AI does not: whatever a skill shows in chat goes to the AI service that runs your agent. The skills keep chat to counts, issue type names, page addresses, and Axcess's own words about an issue type (what it is, why it matters, how to fix it and how to check the fix), which are the same for every website. Page titles stay out of chat, because a page writes its own. In their summaries and messages, any value after "?" or "#" in an address that comes from Axcess, such as a report's address or a page named in an error, shows as "[redacted]". The scan plan shows the website address exactly as you gave it, so you can check it before you agree. You gave that address in chat, so it is already there. The skills read evidence into chat only when you ask, only as the redacted fix brief, and for a report from a sign-in scan they ask you first, for that report. The report skill reads only the part of the brief about the issue type you asked about.
- **You sign in yourself.** A skill never asks for a password or a code and never types one. For a sign-in scan, Axcess opens a browser window on your computer and you sign in to the website there.
- **Nothing starts without your yes.** The scan skill shows you "What this scan will do", the same card the New scan form shows, and starts only after you say yes. That is a rule the agent follows, not a lock: Axcess on your own computer has no sign-in of its own. Keep your agent's permission prompts on if you want a second check.
- **A scan cannot show that a site meets WCAG.** Automated checks find only about a third of accessibility problems. A report says what was checked and what a person still needs to check.

## What `axcess-scan` installs

The first time, and only after you agree, the skill:

1. creates a folder, `~/.axcess` unless you choose another;
2. downloads the Axcess code from https://github.com/lsa-mis/axcess, at the version this skill was checked against;
3. downloads its JavaScript and Python packages, and the Chromium browser that Axcess drives;
4. starts Axcess as a service on your computer only. No other computer can reach it.

Your reports are kept in `~/.axcess/data`. That folder is separate from the Axcess desktop app's data and from any checkout of this repository. The skill refuses a home folder whose data belongs to another Axcess.

The Axcess the skill starts ignores Axcess settings in your environment (variables that start with `AUDIT_`), and it does not start while a settings file (`.env`) is in its data folder. So it runs with Axcess's own defaults, which keep the AI checks on this computer.

You need macOS or Linux, with git, [uv](https://docs.astral.sh/uv/) and Node.js 22.22 or newer. Tesseract is optional: without it a scan cannot read text inside images. The skill tells you what is missing. It never installs these for you.

## How to load the skills

**Claude Code, installed from GitHub.** This is the usual way. Run both commands in a terminal:

```bash
claude plugin marketplace add lsa-mis/axcess
```

```bash
claude plugin install axcess@lsa-mis-axcess
```

The skills then show up as `axcess:axcess-scan` and `axcess:axcess-report` in Claude Code, in a terminal and in the Claude desktop app. If a session that is already open does not list them, start a new one. You do not need a GitHub account or an SSH key: without a key, Claude Code downloads the skills over HTTPS.

To get a newer version later, run both of these commands, then start a new session:

```bash
claude plugin marketplace update lsa-mis-axcess
```

```bash
claude plugin update axcess@lsa-mis-axcess
```

**Claude Code, from a checkout of this repository.** Use this when you change the skills. This works in the Claude desktop app and in a terminal. Run both commands in the top folder of your checkout:

```bash
claude plugin marketplace add "$(pwd)" --scope local
```

```bash
claude plugin install axcess@lsa-mis-axcess --scope local
```

`--scope local` installs the skill for this folder only. Claude Code keeps that setting in `.claude/settings.local.json`, which this repository's `.gitignore` keeps out of git. The skill then shows up as `axcess:axcess-scan` in sessions in this folder. If a session that is already open does not list it, start a new one.

Claude Code reads the skill from the checkout's `skills/` folder, so keep the checkout on a branch that has that folder.

A marketplace name points at one place. If you already added `lsa-mis-axcess` from GitHub, adding it from your checkout points it at the checkout instead, for every install of the plugin. Adding it from GitHub again points it back. To try a change without moving it, load the skills for one session instead.

**Claude Code in a terminal, for one session only:**

```bash
claude --plugin-dir skills
```

**Other agents.** Each skill is a plain folder with a `SKILL.md` and scripts, the Agent Skills format that other agents read too. Download the skills once:

```bash
git clone --depth 1 https://github.com/lsa-mis/axcess.git ~/axcess-skills
```

Then copy both skill folders to the folder your agent reads skills from. OpenAI Codex, Gemini CLI and Cursor read `~/.agents/skills`:

```bash
mkdir -p ~/.agents/skills && cp -R ~/axcess-skills/skills/axcess-scan ~/axcess-skills/skills/axcess-report ~/.agents/skills/
```

GitHub Copilot in VS Code reads `~/.copilot/skills`:

```bash
mkdir -p ~/.copilot/skills && cp -R ~/axcess-skills/skills/axcess-scan ~/axcess-skills/skills/axcess-report ~/.copilot/skills/
```

Keep the two folders side by side: the report skill runs the scan skill's scripts from the folder next to it. To update, run `git -C ~/axcess-skills pull`, then your copy command again. These folders come from each agent's own documentation on 15 December 2026. If the skills do not show up, check where your agent reads skills from now.

The skills have been checked in Claude Code only. Another agent has to be able to run commands on your computer and ask you questions. What it shows in chat goes to the AI service that runs it, as the first fact at the top of this page says.

## The skills

| Skill | You ask | What it does | State |
|---|---|---|---|
| `axcess-scan` | "Scan this site", "scan the pages behind our sign-in", "how is the scan going?" | Installs or starts Axcess, asks for the scan settings, runs a public scan or a sign-in scan the way the New scan form does, then shows progress and a results summary | Built |
| `axcess-report` | "What should we fix first?", "Why is this an issue?", "Which pages have it?", "What did this scan not check?" | Answers questions about one report from its stored evidence, in the words of Axcess's Issues page, issue guidance and Coverage page | Built |
| `axcess-export` | "Give me the Excel file", "the ITS technical review", "the fix brief" | Makes a download of a report, with the choice to remove private details (redact) | Planned |
| `axcess-compare` | "What changed since the last report?" | Says what is new, still found and no longer found between two reports of one site | Planned |
| `axcess-fix` | "Fix these in my code and check each one" | Works through the fix brief in your code and re-checks each place | Planned |
| `axcess-documents`, `axcess-images` | "Which PDFs have problems?", "Help me write alt text" | Reviews a report's documents and images | Planned |
| `axcess-tickets` | "Make Jira tickets from this report" | Hands a report's Excel export to a ticket-writing skill | Planned |
| `axcess-review` | "Mark these fixed", "add an issue note" | Changes an occurrence's status or review notes, each change confirmed on its own | Not decided. `AGENTS.md` rules out tools that change a status in a first release |

## What `axcess-scan` does not do yet

Use the New scan form in Axcess for these:

- a scan that uses a site's search box;
- "Sign in to Google for Google files";
- a browser name you type yourself.

It runs on macOS and Linux. It has been checked on macOS only. Windows is not supported.

## If you change Axcess, you can leave this folder alone

The skills are not part of the product. Nothing in this folder is built or shipped with Axcess. `make lint`, `make test` and the checks GitHub runs on pull requests (CI) leave out the skills and their tests. A pull request that changes only skill files (this folder, the `test_skill_*.py` tests and `.claude-plugin/`) starts none of those checks. The public site leaves them out too: its build reads nothing from this folder, and a change here does not publish the site again.

A skill talks to an Axcess that it installed itself, at one fixed version (see "The pinned version" below). So a change you make to Axcess, the New scan form included, reaches a skill only when someone moves that version. You do not need to read, update or test anything here.

## For people who change the skills

**The skill runs the form's own code.** `axcess-scan/scripts/form_policy.mjs` bundles these files from the installed Axcess and calls their functions, so the skill sends what the form sends:

- `src/audit/web/frontend/src/components/newScan/scanPolicy.ts`, `copy.ts` and `userAgents.ts`
- `src/audit/web/frontend/src/lib/terms.ts`, `labels.ts` and `scanProgress.ts`

The report skill runs the same script (its `reading` command) for the words of the Issues page: "How sure", statuses, check names, the WCAG criterion line and the Coverage page's names for how Axcess checks a criterion. Both skills share `axcess_env.py` and the scan skill's `evidence` command.

If a newer Axcess renames or removes something those files export, the skills stop with a message that names it. `REQUIRED` in `form_policy.mjs` lists every name they use.

**A few rules are copied, because they live in screen components.** Each copy is marked `Mirrors:` in the scripts, with the file it comes from: `ChecksGroup.tsx`, `LocalAiGroup.tsx`, `SpeedGroup.tsx`, `ScanSummaryCard.tsx`, `LocalLoginScan.tsx`, `ReportSummary.tsx`, `ScanProgress.tsx`, `MethodCoverageLedger.tsx` (but not its Click-Through count, which misses an occurrence past a row's three sample locations; `_found_text` in `axcess_report.py` says why), the WCAG criterion cell, the table row, the order sentence and the "How sure" counts in `routes/Issues.tsx`, the issue guidance in `IssueEvidence.tsx`, the pages heading in `IssuePagesTable.tsx`, the sort words in `components/table/sort.ts`, the criterion lines in `components/coverage/ChecksView.tsx`, `plain_text` in `src/audit/web/screen_reader_checks.py`, the rule in `api_scan_detail` (`src/audit/web/server.py`) that counts again the pages of a report that is not completed, a count the pages route gives as its `total`, and in `src/audit/exports/fix_brief.py` its `_heading`, its open-occurrences line and its layout, which `evidence --issue` cuts to one issue type. The copies must match those files as they are at the pinned version.

**One check, run on request.** `make skills-check` lints this folder and runs the five tests below. Nothing else runs them. Run it before you change a skill or move the pinned version, and say in your pull request that it passed, and on which commit. A pull request that changes only skill files shows no checks from GitHub, so that sentence is its only record of a check.

| Test | What it proves |
|---|---|
| `tests/unit/test_skill_axcess_scan.py` | The scan scripts' own rules: plan ids, refusals, exit codes, what may reach chat |
| `tests/unit/test_skill_axcess_report.py` | The report script's own rules: one report per answer, nothing a page wrote, bounded lists, the fix brief cut to one issue type |
| `tests/ui/test_skill_form_parity.py` | The form in a browser and the skill build the same request and the same summary |
| `tests/ui/test_skill_sign_in_routes.py` | The sign-in commands work against the real routes |
| `tests/integration/test_skill_scan_fixture_site.py` | A public scan of the local fixture site, start to summary |

The check compares the skill with the Axcess code in your checkout. A person who uses the skill gets the pinned version instead, so run the check on a checkout whose Axcess code is the pinned commit.

**The pinned version.** `PINNED_COMMIT` in `axcess-scan/scripts/axcess_env.py` is the commit of `main` that an install downloads. To make the skill follow a newer Axcess, merge `main` into your branch, run `make skills-check`, update the copied rules until it passes, and set `PINNED_COMMIT` to that commit of `main`. Release tags are not used, because the release workflow deletes old ones.

**The plugin's version.** Raise `version` in `.claude-plugin/plugin.json` with every change to this folder. Claude Code keeps an installed plugin by its version, so an install gets a change only under a new number.

**The plugin's icon.** `.claude-plugin/icon.png` is a copy of `desktop/assets/axcess.png`, the Axcess app icon. If the logo changes, copy the new one here and raise the version.

**Adding a skill.** Give it its own folder here with a `SKILL.md`. Reuse `axcess_env.py` for the instance and for requests, so every skill talks to this computer only. Keep to the four facts at the top of this page, and to the "Agent skills" section of `AGENTS.md`.

Eval cases for each skill are in `evals/<skill>/`, in the layout `claude plugin eval` reads.
