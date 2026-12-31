# Each check describes its own settings: plan

Drafted 2026-12-31 on the `check-settings` branch, which starts from
`browser-check-list` (49808bd3). The table at the end has the status of each
step. The plan before this one is
[One list of browser checks](browser-check-list-plan.md).

## Goal

A browser check's folder already says how it runs, what it is called and what a
report says about it. This plan adds what a person can choose about it: its
settings, and the questions New scan asks. A check that is added to the list
then has its controls on New scan, its options in the `axcess` command and its
inputs in the tools for AI agents, with no code written for it in any of them.

**A check describes its controls. It does not contain code for them.** Axcess
draws them from the description with the controls it already has. The developer
agreed to this on 2026-12-31. Rejected: a check that brings its own interface
code. Each check would then look and behave in its own way, its accessibility
could not be promised, the command and the agent tools could not use it, and a
downloaded check could change the app's screens.

**Everything a person sees and everything a scan does stays the same.** The
names in the API, in stored reports and in the command do not change.

## The form check, the hardest one

It asks one question with three answers, and stores two settings:

| Answer on New scan | `skip_forms` | `send_empty_forms` |
| --- | --- | --- |
| Don't check forms | true | false |
| Check forms, and stop them from being sent | false | false |
| Check forms, and send empty ones to this site | false | true |

It also starts as another answer in a sign-in scan, has more to say there, and
means "off" where an older report or program says nothing of it. The other five
checks have one switch each. The motion check has one thing more: a part of it
needs the vision model, and the form says so.

So a description has two parts, both in the check's `check.json`:

1. **`settings`**: what is stored, by the name it has in the API. The first one
   turns the check on or off. Each has its default, its default behind a
   sign-in if that differs, and its words in the command. A setting is on or
   off, a whole number with limits, or one of a list of words.
2. **`new_scan`**: the controls, in order. A control is a switch for one
   setting, a number for one setting, or a question whose answers each set one
   or more settings.

A setting other than the first counts only while the check is on. Its control
shows only then, and Axcess stores its default otherwise.

JSON has no comments, and these words have reasons that the next person needs.
So any part can have a `why`, which nothing shows.

## What reads it

| Place | Before | After |
| --- | --- | --- |
| `CrawlConfig`, stored settings | Seven typed fields, one by hand in the stored settings | Made from the descriptions |
| `scan_defaults.json` | Seven values, the reasons in `scan_defaults.py` | The check's own |
| `ScanFormSettings`, `LocalLoginScanRequest` | Seven fields each | Made |
| `ScanChoices`, `SignInOpen` (command, agent tools) | Seven options and two more, and rules for the form check | Made |
| `api/types.ts` | Seven fields, twice | Worked out from the JSON |
| `scanPolicy.ts` | Six lists | Read |
| `ChecksGroup.tsx`, `LocalAiGroup.tsx`, `copy.ts` | A control and its words for each check | One component, `CheckControls.tsx` |
| Quick retry, the coverage page, the summary | An `if` for a check | Read |

## What stays Axcess's

- Which controls exist, how they look and how they work.
- Where a check's controls are: with the page checks, or under Local AI checks.
  A check names one of the two. The switches come first and the questions last,
  as the developer chose on 2026-12-18.
- That a request is refused when a value is of the wrong kind or out of range.
- The hosted sign-in service's fixed settings (`protected_api.py`).
- The document, image and AI wording checks. They are not browser checks.

## Later, not in this plan

- **Load a check from a folder on this computer**, for developers. The app is
  built with the descriptions in it, so this needs the server to put them in
  the page it sends. Only `lib/browserChecks.ts` reads them, so only it changes.
- **Download and install a check.** Its code acts in the pages a person scans,
  signed in too, so who may publish one has to be decided first.

## Steps

| Step | What | Status |
| --- | --- | --- |
| 1 | The description's form, and the form check's | Not started |
| 2 | The other five checks | Not started |
| 3 | The server: stored settings, defaults, requests | Not started |
| 4 | The command and the agent tools | Not started |
| 5 | The app | Not started |
| 6 | Docs and tests (written, not run) | Not started |
| 7 | Compare with before, then try to break it in the real app | Not started |
