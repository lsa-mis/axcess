# When a step does not work

Read this when a script exits with 1, 4 or 5, or an install step fails. Every script prints one JSON object. Start with its `message`: it says what happened, in plain words.

Three rules hold in every case:

- Do not work around a refusal. Exit 6 means the person must do or agree to something. Ask them.
- Do not switch to another way of starting a scan. `audit crawl` and requests sent by hand run a different scan from the one the form runs.
- Do not delete anything under the Axcess folder (`home` in `status`, by default `~/.axcess`) unless the person asks. Their reports are in its `data` folder.

## Getting Axcess ready

| What you see | What it means | What to do |
|---|---|---|
| `check` exits 6 with `missing` | A tool that an install needs is not on this computer | Give the person each tool's `needed_for` and `install_page`. They install it. Then run `check` again |
| `check` says Node.js is too old | Axcess needs Node.js 22.22 or newer | The person updates Node.js |
| `tesseract` is not found | Optional. Without it, a scan cannot read text inside images | Say so. The scan can still run; the image text check will not |
| `install` exits 6 | It was run without `--agree` | Ask the person first, with the `install_would` list |
| `install` exits 1 with `step` and `log_tail` | That step failed and nothing later ran | Read `log_tail`. The usual causes are no network, a full disk, or a tool that is too old. After a fix, run `install --agree` again: it continues from the failed step |
| `install` exits 4, "was left alone" | The code folder has something in it that this skill did not put there | Tell the person. Do not empty the folder |
| `install` exits 4, "Axcess is running from" | Axcess is running from this home, or another install is under way. Installing would change the code and packages under it | Wait for the other install, or run `axcess_env.py stop` (it refuses while a scan runs or a sign-in waits), then `install --agree` again |
| `install` or `start` exits 4, "Two Axcess servers on one data folder" | The home folder's `data` folder belongs to another Axcess: it is the data folder of the code the skill runs, or it already holds a database this skill did not set up | Choose another home folder with `--home`, or leave it out to use `~/.axcess`. Never point the skill at another Axcess's data |
| `start` exits 6, "not installed yet" | Axcess is not installed yet | Run `check`, then `install` |
| `start` exits 6, "The last install did not finish" | An install stopped partway, an upgrade included, so the code, packages and web interface may not match | Run `install --agree` again. It redoes the steps for this version |
| `start` exits 6 with `settings_file` | A settings file (`.env`) in the data folder would change how Axcess runs, for example where its AI checks send pages | Ask the person to move it out of the folder. The skill runs Axcess with its own settings only |
| `install` exits 4, "A git command may still be working" | An install was stopped a moment ago, and its git command may still be finishing | Wait two minutes, then run `install --agree` again. It continues where the stopped install left off |
| `start` exits 3, "being installed right now" | An install is running | Wait for it to finish, then run `start` again |
| `start` exits 4, "An install changed Axcess while this start was getting ready" | An install ran, or stopped part-way, while `start` was getting ready | Run `start` again. If it says the last install did not finish, run `install --agree` first |
| Commands keep exiting 5 with `not_answering`, but the Axcess page opens in a browser | This skill sends a scan only to a server it sees listening as the one it started (with lsof, or /proc on Linux). It cannot see that here, or another program holds the port | Check that `lsof` runs on this computer (macOS has it). If another program holds the port, run `stop`, then `start` again: it picks a free port |
| `start` exits 1, "Another program took port" | Another program, such as another Axcess, took the free port `start` picked before the server could use it | Run `start` again: it picks a free port |
| `start` exits 1, "stopped while it was starting" | The server ended at once | Read `log_tail`. A message about the database being updated by another process means another Axcess is using the same data folder |
| `start` was cut off before it finished, for example by a time limit | The server it launched keeps running. Its record was written at launch, so the skill can still find it | Run `status`. It shows the server running, or `not_answering` while it is still starting. Wait until `status` says it is running |
| `start` exits 5, "Another process is using" | An install is under way, or a server holds the data folder but does not answer | Wait for the install to finish, or a few seconds, and run `status`. If it stays that way, tell the person; do not end processes yourself |

## Planning and starting

| What you see | What it means | What to do |
|---|---|---|
| Any command exits 5, "Axcess is not running" | The server this skill started is not there | Run `axcess_env.py start`. Reports are kept: nothing is lost by a restart, except a scan that was running, which Axcess marks as stopped |
| Any command exits 5 with `not_answering` | The server this skill started is running but did not answer within 5 seconds: it may still be starting, for example after a `start` that was cut off, or it is busy | Wait a moment and try again. Its record is kept. If it stays that way, tell the person: `stop` refuses without `--force`, because nobody can tell what stopping it would end |
| `stop` exits 1, "did not stop within 40 seconds" | Axcess did not finish shutting down | Ask the person, then run `stop --force`: it ends Axcess at once, with the browser and Alfa processes it started |
| Exit 5, "no longer has ... in its form code" | This version of Axcess changed the form's code, and the skill has not caught up | Do not guess the settings. Tell the person the skill needs an update, and that the New scan form in Axcess still works |
| `plan` exits 2 with `errors` | The form's own checks refused a setting | Each message says what to change. Fix it with the person and plan again |
| The rule check tool "Alfa" or "Both" is not available, and the reason says to run `make alfa-install` | The second rule check tool (Siteimprove Alfa) is not installed. The reason is Axcess's own and names a developer command | Tell the person it is one more download. After a yes, run `axcess_env.py stop`, then `install --agree --with-alfa`, then `start`, then `settings` again. An install refuses while Axcess runs, and `stop` refuses while a scan runs or a sign-in waits |
| `install` says Alfa "was set up for another version, so it was removed" | A new Axcess version came in without `--with-alfa`. Alfa's packages from the old version would otherwise have run with it | Tell the person. If they want Alfa, after a yes run `axcess_env.py install --agree --with-alfa` |
| `start` exits 2, "does not match its id" | The saved plan was changed after the person saw it | Plan again and show the new summary |
| `start` says `already_started` | That plan has already started a report. Each plan starts one scan | Give the person that report. To scan again, run `plan` again and ask the person again |
| `start`, `sign-in open` or `sign-in start` exits 3, "Another command for this plan is still running" | One command for a plan runs at a time, and another one waited more than two and a half minutes | Wait for the other command to finish, then run this one again. It will see what the other one did |
| `start` says it "cannot tell whether the scan started" | The start request got no answer. Axcess may have made the report anyway | Run the same `start` again. It looks at every report that started since and takes a public report with this plan's address and settings. It never sends the plan again |
| `start` exits 6, "Axcess shows no report from it yet" | A start got no answer, and no report from it appeared within 15 seconds. It may still begin a scan, so the plan is not sent again | Run `start` again in a minute: it only looks. If still no report appears, check the reports in Axcess with the person, then run `plan` again and ask the person again |
| `start` says "Axcess had started this plan's scan" | The report was found after a lost answer | Give the person that report. Treat it as one this skill did not start: `evidence` asks for the person's yes first |
| `start` exits 6 with `reports` | A start got no answer, and those reports could be this plan's: more than one matches, one agrees on only its address or only its settings, or Axcess did not show one's settings | Show the person those reports. Do not start again from that plan; plan again if they want another scan |
| `start` exits 4, "A scan is already running" | Axcess runs one scan at a time, and made no report from this start | Say which report is running. Watch it, or stop it only if the person asks. Run `start` again once that scan has ended |
| `start` exits 4 with another message | Axcess refused the request | Relay the message as it is |
| `settings_match` is false | Axcess stored different settings from the plan | Tell the person each entry in `settings_differences`. The scan is running with what Axcess stored |

## Sign-in scans

| What you see | What it means | What to do |
|---|---|---|
| `sign-in open` exits 6 | This session is not on the computer Axcess runs on, or has no screen | A sign-in scan cannot run from here. Say so |
| State `failed` | The window could not open | Check the website address. If Chromium is missing, run `axcess_env.py stop`, then `install --agree` (it puts Chromium back), then `start`, then `sign-in open` again. An install refuses while Axcess runs. The plan is still saved |
| State `expired` or `gone` | The kept sign-in was forgotten, or Axcess was restarted | Run `sign-in open` again. The plan is still saved |
| `sign-in open` exits 4 and names another sign-in | One sign-in waits at a time, and this one is not this plan's. After a lost answer, it does not show exactly this plan's address and settings | Ask whether to cancel the other one. Never start it from this plan |
| `sign-in open` says it "cannot tell whether the sign-in window opened" | The open request got no answer. Axcess may have opened the window anyway | Run the same `sign-in open` again. Axcess never opens a second window, and this plan takes the waiting one only when Axcess shows it with exactly this plan's address and settings |
| `sign-in open` says "Axcess had opened this plan's sign-in window" | The window was found after a lost answer | Go on as usual: relay `sign_in.says` |
| `sign-in start` exits 4, "A scan is already running" | Axcess has kept the sign-in | Wait for the running scan, then run `sign-in start` again within the time left |
| `sign-in start` says it "cannot tell whether the sign-in scan started" | The start request got no answer. Axcess may have started the scan anyway | Run the same `sign-in start` again. It looks for this sign-in's report and never sends the start again |
| `sign-in start` exits 6, "Axcess shows no report from it yet" | A start got no answer, and no report from it appeared within 15 seconds. It may still begin a scan, so it is not sent again | Run `sign-in start` again in a minute: it only looks. If still no report appears, check the reports in Axcess and run `sign-in status` with the person, before you cancel the sign-in and run `plan` again |
| `plan` exits 2, "has a user name or a password in it" | The address the person gave carries a user name or a password (`user:password@site`) | Do not repeat it. Ask for the address without it, and suggest they change that password. For pages behind a sign-in, plan a sign-in scan |
| `sign-in start` says "Axcess had started this sign-in scan" | The report was found after a lost answer | Give the person that report, and watch it |
| The scan ends as Failed, every page was a sign-in page | The sign-in did not carry into the scan | See "After the scan starts" in `sign-in-scans.md` |

## While a scan runs, and after

| What you see | What it means | What to do |
|---|---|---|
| `watch` exits 3 again and again | The scan is still running. Large sites take hours | Tell the person it carries on by itself. Check less often |
| `stop` says `stopped` is false | The scan had already ended, so there was nothing to stop | Tell the person its `status`. Nothing was changed |
| The status is "Failed" | The scan ended early | `summary` still works. Read "Why it failed" in "How this scan ran" and relay it |
| The status is "Stopped" or "Not finished" | Someone stopped it, or Axcess closed while it ran | It is still a report. Say how many pages were visited. "Not finished" can be carried on from the report page in Axcess |
| The report address does not open | Axcess is not running | Run `axcess_env.py start`, then open the address again. The port can change; use the new `report_url` from `summary` |
| `summary` shows no issue types | Nothing was found by the checks that ran | Say which checks ran and which did not. Never say the site has no problems |
| `summary` exits 4, "no summary was made" | Axcess did not return the report's results | Do not tell the person anything was or was not found. Open the report in Axcess, or run `summary` again later |
| `evidence` exits 6 | The report needs the person's yes first | Ask, for this report, then pass `--agree` |
| `evidence` exits 4, "did not mark this fix brief as redacted" | Axcess returned a brief without its redaction mark | Nothing was saved. Tell the person, and point them to the report in Axcess |

## Stopping and removing

- `axcess_env.py stop` stops the server. It exits 4 while a scan runs or a sign-in waits, including a Google sign-in opened from the New scan form, and when Axcess does not say clearly whether one does (`activity_known` is false). Ask the person before you pass `--force`: a running scan would be marked as stopped, and a waiting sign-in would be forgotten. With `--force`, an Axcess that does not stop within 40 seconds is ended at once.
- `stop` and `status` use only the Axcess this skill launched from this home folder. If the process that was launched has ended, they say Axcess is not running, even when another Axcess answers on the same port.
- To remove Axcess, the person deletes the Axcess folder themselves. Tell them that `data` inside it holds every report, and that deleting it cannot be undone.

## Where to look

| File | What is in it |
|---|---|
| `run/install.log` | The output of every install step |
| `run/server.log` | What the server printed when it started |
| `data/logs/axcess.log` | Axcess's own log while it runs |
| `run/plans/`, `run/runs/` | The plans this skill saved, and which report each one started |
| `run/evidence/` | Fix briefs saved by `evidence` |

All paths are inside the Axcess folder. These logs can hold page addresses from the person's scans. Read only the lines you need, and do not paste a log into chat.
