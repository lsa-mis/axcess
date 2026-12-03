# Axcess skills

This folder holds skills that let a chat-based coding agent work Axcess for you. A skill is a set of instructions and scripts the agent follows. You say what you want in plain words; the agent asks what it needs, runs the scripts, and tells you the result.

One skill is built: `axcess-scan`. The rest are planned and listed below.

## Before you use a skill

Read these four facts first. They do not change from skill to skill.

- **Chat is not local.** Axcess's own AI runs on your computer and uploads nothing. An agent's AI does not: whatever a skill shows in chat goes to the AI service that runs your agent. The scan skill keeps chat to counts, issue type names and page addresses. In its summaries and messages, any value after "?" or "#" in an address that comes from Axcess, such as a report's address or a page named in an error, shows as "[redacted]". The scan plan shows the website address exactly as you gave it, so you can check it before you agree. You gave that address in chat, so it is already there. The skill reads evidence into chat only when you ask, only as the redacted fix brief, and for a report from a sign-in scan it asks you first, for that report.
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

**Claude Code, from a checkout of this repository.** This works in the Claude desktop app and in a terminal. Run both commands in the top folder of your checkout:

```bash
claude plugin marketplace add "$(pwd)" --scope local
```

```bash
claude plugin install axcess@lsa-mis-axcess --scope local
```

`--scope local` installs the skill for this folder only. Claude Code keeps that setting in `.claude/settings.local.json`, which this repository's `.gitignore` keeps out of git. The skill then shows up as `axcess:axcess-scan` in sessions in this folder. If a session that is already open does not list it, start a new one.

Claude Code reads the skill from the checkout's `skills/` folder, so keep the checkout on a branch that has that folder.

**Claude Code in a terminal, for one session only:**

```bash
claude --plugin-dir skills
```

**Claude Code, installed from GitHub.** This works once this folder is on the repository's default branch.

```bash
claude plugin marketplace add lsa-mis/axcess
```

```bash
claude plugin install axcess@lsa-mis-axcess
```

**Other agents.** Each skill is a plain folder with a `SKILL.md` and scripts, so an agent that reads skills can be pointed at `skills/axcess-scan`. The skills have been checked in Claude Code only.

## The skills

| Skill | You ask | What it does | State |
|---|---|---|---|
| `axcess-scan` | "Scan this site", "scan the pages behind our sign-in", "how is the scan going?" | Installs or starts Axcess, asks for the scan settings, runs a public scan or a sign-in scan the way the New scan form does, then shows progress and a results summary | Built |
| `axcess-report` | "What should we fix first?", "Why is this an issue?", "What did this scan not check?" | Answers questions about one report from its stored evidence | Planned |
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

## For people who change Axcess

**The skill runs the form's own code.** `axcess-scan/scripts/form_policy.mjs` bundles these files from the installed Axcess and calls their functions, so the skill sends what the form sends:

- `src/audit/web/frontend/src/components/newScan/scanPolicy.ts`, `copy.ts` and `userAgents.ts`
- `src/audit/web/frontend/src/lib/terms.ts`, `labels.ts` and `scanProgress.ts`

If you rename or remove something those files export, the skill stops with a message that names it. `REQUIRED` in `form_policy.mjs` lists every name it uses.

**A few rules are copied, because they live in screen components.** Each copy is marked `Mirrors:` in the scripts, with the file it comes from: `ChecksGroup.tsx`, `LocalAiGroup.tsx`, `SpeedGroup.tsx`, `ScanSummaryCard.tsx`, `LocalLoginScan.tsx`, `ReportSummary.tsx`, `ScanProgress.tsx`, `MethodCoverageLedger.tsx`, the WCAG criterion cell in `routes/Issues.tsx`, and `_heading` in `src/audit/exports/fix_brief.py`. Change one of those and you change the copy too.

**The tests that keep the two in step:**

| Test | What it proves |
|---|---|
| `tests/unit/test_skill_axcess_scan.py` | The scripts' own rules: plan ids, refusals, exit codes, what may reach chat |
| `tests/ui/test_skill_form_parity.py` | The form in a browser and the skill build the same request and the same summary |
| `tests/ui/test_skill_sign_in_routes.py` | The sign-in commands work against the real routes |
| `tests/integration/test_skill_scan_fixture_site.py` | A public scan of the local fixture site, start to summary |

**The pinned version.** `PINNED_COMMIT` in `axcess-scan/scripts/axcess_env.py` is the commit of `main` that an install downloads. Move it when the skill needs a newer Axcess, after the tests above pass at that commit. Release tags are not used, because the release workflow deletes old ones.

**Adding a skill.** Give it its own folder here with a `SKILL.md`. Reuse `axcess_env.py` for the instance and for requests, so every skill talks to this computer only. Keep to the four facts at the top of this page, and to the "Agent skills" section of `AGENTS.md`.

Eval cases for each skill are in `evals/<skill>/`, in the layout `claude plugin eval` reads.
