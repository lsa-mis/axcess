# The `axcess` command and the agent (MCP) server: plan

Drafted 2026-12-04. Status of each step is kept in the table at the end.

## Goal

A person at a terminal, and an AI agent, can do everything the Axcess app
window can do: start and stop scans, read reports, change an occurrence's
status, fill in manual checks, and save exports. One more command opens the
app window at any screen in any state, for the things a person has to look
at.

## Decisions (the developer, 2026-12-04)

1. **One list of actions, three ways in.** The app window, the `axcess`
   command and the MCP server all reach the same server functions
   (`/api/*`). The command and the MCP server never read or write the
   database themselves.
2. **A plain command line**, not a full-screen terminal interface (TUI)
   and not a chat inside the command. Agents and screen readers both work
   best with commands that print lines and JSON. The person's own agent
   (Claude Code, Hermes, others) is the chat.
3. **MCP has every action, without the first-release limits** that
   AGENTS.md set for the in-app chat. Confirmation lives in the agent's own
   client (Claude Code asks before each tool call unless the person allows
   it), not in Axcess.
4. **Signed-in reports through MCP and the command: only if the person
   approves.** Off by default; a setting the person turns on.
5. **The in-app chat (not built yet) keeps the read-only, report-scoped
   tools** of AGENTS.md, unless the person approves more.

## How it fits together

```text
   app window (React)      axcess command        axcess mcp (agents)
            \                    |                     /
             \            action catalogue            /
              \       (src/audit/actions/, each      /
               \       action described once)       /
                ----------> the app's server <-------
                                  |
                       data/audit.db + data/blobs/
```

- **The server is the only writer.** It already allows one scan at a time
  (`crawl_state`), so a scan started from a terminal and one started in the
  window cannot run together, and the window shows terminal work live.
- **The action catalogue** (`src/audit/actions/catalogue.py`) lists each
  action once: its plain-language name (`report list`, `issue show`), a one
  line description, its input as a Pydantic model, and the server route it
  calls. The command's subcommands and the MCP tools are generated from it.
  Neither copies the other.
- **A test keeps "everything the app can do" true**: every server route is
  in the catalogue or in a list of routes left out, each with its reason
  (`tests/unit/test_action_catalogue.py`).
- **Finding the server, and proving the right to use it.** A running
  server makes a random key for each launch and writes `server.json` (its
  address, process id and that key) to its data folder, readable only by
  the person's own account, and removes it when it stops. The command reads
  it and sends the key with every request; `--server` or `AXCESS_SERVER`
  overrides the address. When the server is hosted with
  `AUDIT_ACCESS_TOKEN`, the command sends that token from the environment
  instead. This is the security review's fix H1 (below), so the command
  is built on it rather than on today's open local server.
- **Requests are marked** with `X-Axcess-Client: command-line` or `mcp`, for
  the server's record of actions (review item "no security event log"). The
  mark is not what grants access; the key is. Decision 4 does not depend on
  it: any request with the key in a header counts as a program's (step 8).

## What the security review (2026-12-03) changes

Don DuChateau's OWASP review of commit f976648 found that the local server
answers any request that reaches its port (H1), with no Host or Origin
check. The command and the MCP server give that same server to agents, so
they must not go out on top of it as it is.

- **H1 and M6 come first** (step 3): reject a request whose Host is not a
  loopback name and a changing request whose Origin is not the app's own,
  for every route, using the guard the sign-in routes already have
  (`_require_local_login_request`). Add the per-launch key: the desktop
  shell gives it to the server and the window; `server.json` gives it to
  the command. `server.json` itself is written readable only by its owner
  (0600), which keeps the key private; the data folders keep the
  permissions they have (M5 is left open, see "Security fixes: High
  first").
- **H3 (the scanner fetches any address a page names) matters more with
  agents.** An agent acting on text from a scanned page can be steered to
  scan an internal address. Ship the egress policy for public scans before
  the MCP server (step 7).
- **Record agent actions.** Scan starts, deletions, exports and status
  changes from the command or MCP go in a security event log with the
  client mark (the review's A09 gap).
- **H4 (scan browsers run without Chromium's sandbox) has a known limit.**
  Turning the sandbox on, as the review asks, also needs user namespaces,
  which Ubuntu 23.10 and later block. The AppImage already turns the app
  window's sandbox off there, or the app would not start (commit 41b1efcb).
  The review's "fail with a clear message" would stop scans on those
  systems. That fix needs its own decision; it does not block this plan.
- H2 and H5 do not depend on this plan (both built, steps 3d and 3f). The
  Medium and Low findings are left open (see "Security fixes: High first").

## Output rules

- Every command takes `--json`. Agents read that. Without it, the command
  prints plain-language lines (docs/plain-language.md), never raw values
  such as `in_progress`.
- Exit codes mean something: 0 done, 2 wrong input, 3 Axcess is not
  running, 4 not found, 5 refused because of the current state (a scan is
  already running, a report has nothing left to scan), 1 anything else.
- No questions when there is no terminal. An action that needs a choice is
  refused with a message naming the option to add.
- Progress is printed as plain lines, not spinners. `NO_COLOR` is honoured.
- Every result that names a report, issue, page or occurrence includes its
  in-app address, so `axcess open` can show it to the person.

## `axcess open`: any screen, any state

- `axcess open /scans/12/pages/34/inspect?selector=…&state=3` moves the app
  window there, starting the app if it is not open. Only Axcess's own
  addresses are accepted, never an outside URL. No `axcess://` link scheme:
  any web page could trigger one.
- The desktop shell (`desktop/src/main.cjs`) reads `--open=<address>` on
  launch and from a second launch (`second-instance`), and checks it with
  the same rule.
- "Any state" needs each screen to keep its visible state in its address.
  The Inspector, Issues, Documents, Findings, Images and New scan already
  do. Report summary, Issue detail, Page evidence, Image detail, Document
  detail and Settings keep none. Moving that state into the address also
  makes Back and shared links work. Done a few screens at a time.
- **As built (step 11, 2026-12-10).** Each on-or-off part of a screen is
  one parameter, present when on (`hooks/useAddressFlag.ts`), and every
  change replaces the history entry, as the tables' filters do:
  - Issue detail: `?guidance=open` (the Issue guidance dialog).
  - Image detail: `?view=larger` (the larger image). Its zoom is not kept:
    each step is a multiple of the picture's width as one window fits it.
  - Image detail and Document detail, the pages table
    (`AppearsOnPagesTable`): `?sort=title_asc|url_desc…` and `?q=`, the
    names the Documents and Issues tables use; `?page=` was there already.
  - Report summary of a running scan: `?details=shown` (Show details) and
    `?updates=paused` (Pause live updates).
  - Page evidence keeps nothing but its address already (the occurrence is
    in the path). Settings shows saved settings, not a view: nothing to keep.
  - A dialog opened from an address has no button that opened it, so
    closing it leaves focus at the start of the page, where the browser
    puts it.

## Installed copies

- PyInstaller builds a second, console program named `axcess` in the same
  bundle as `axcess-server` (`desktop/backend.spec`), sharing its Python
  libraries, Chromium and OCR runtime.
- When it runs from the bundle, it uses the desktop app's data folder (the
  one `desktop/src/runtime.cjs` gives the server today). That rule moves to
  one place both can read, not a copy.
- PATH: the Windows installer adds it (a checkbox); .deb and .rpm link it in
  `/usr/bin`; the AppImage and macOS get an "Install terminal command" menu
  item (`~/.local/bin`, and `/usr/local/bin` with one admin prompt on
  macOS).
- Unknown: how much two programs can share in one signed and notarized
  macOS bundle. Check first.

### Steps 10 and 12 as built (2026-12-10)

The developer asked to finish every step left so the command works in the
Windows, macOS and Linux builds (2026-12-10). Built together, since the
installed command needs a server when the app is closed. Details for
maintainers: `docs/desktop-app.md`, "The `axcess` command in the installed
app".

- **Second program**: `axcess` (console) beside `axcess-server` in one
  PyInstaller folder, sharing its libraries.
- **The data folder rule in one place**: `serverEnvironment` in
  `desktop/src/runtime.cjs`, used by the window. The command runs the app's
  own program as plain Node with `src/command-environment.cjs` to ask it
  (`audit/installed_app.py`); no display needed, 0.17 s. The window now sets
  `userData` from the same rule (`desktopPaths`), which is Electron's own
  default written out, so no existing data folder moves. Rejected: the same
  rule copied into Python (rule 9).
- **Step 10, the server without a window**: `find_server(start=…)` starts
  `axcess-server --background --stop-when-idle 30`
  (`audit/actions/background.py`) for the command, MCP and `axcess open` run
  from source; `axcess open` with the installed app closed starts the app.
  One server per data folder (`server.lock`, exit 75); the window uses a
  running one and keeps it alive (`/health` each minute).
- **Changed from the plan above, PATH**: one setting on every system,
  Settings > "Command and AI agents" > "The axcess command in your terminal"
  (`audit/terminal_command.py`), instead of an installer checkbox on Windows
  and a menu item on macOS and the AppImage. Why: one way to do one thing; the
  AppImage and the Windows zip have no installer; the menu bar is hidden on
  Windows and Linux; an installer page would also need to pass the
  installer's Axe.Windows check. The `.deb` and `.rpm` packages are not built
  (`make:linux` makes the AppImage only), so no `/usr/bin` link.
- **Shown on this computer (Linux, 2026-12-10)**: from source, a command with
  no server started one (3.9 s) and the next used it (0.7 s); a second server
  on the same reports ended with 75; a `server.json` left by a killed server
  was replaced; three commands at once got one server; a server unused for
  6 s stopped within one 30 s check and removed its file. The real Electron
  program in plain-Node mode, with this branch's `app.asar`, gave the command
  `~/.config/Axcess/data` with an empty environment. The desktop window run
  from source used a server the command started (link made and used), left
  it running when closed, and without one started its own, which the command
  then used and which ended with the window.
- **Shown with the Linux AppImage the desktop build made (2026-12-10)**, run
  with an empty environment and a throwaway home folder: the command, run
  through the AppImage mount as the terminal script runs it, found
  `~/.config/Axcess/data`, started the server from the AppImage in the
  background (6 s) and listed reports; that server kept running after the
  command's mount ended. Settings' "The axcess command in your terminal",
  turned on in the browser, wrote `~/.local/bin/axcess` and said the folder
  is not on PATH; that script then ran `report list` (1.9 s), `--help` and an
  MCP `initialize`; turned off, the file went. A program asking the same was
  refused (403), and the security log has all three. At 320 px the row's
  file paths ran past the card; fixed (they wrap) and seen again.
- **Shown by the desktop build on macOS and Linux**: `verify-packaged.cjs`
  ran the packaged command's help, a report list through a background
  server, and MCP.
- **Not shown**: macOS's password prompt and signing, and Windows' `Path`
  (unit tests only); the Windows packaged check is in the desktop build.

## What is left out, and why

- **Actions that need a person in a browser**: logging in for a sign-in
  scan, Google sign-in. The command can start them and `open` the window
  where the person finishes.
- **The protected-scan companion API** (`/api/agents/*`) is machine to
  machine, with its own mTLS identity. It is not an app action.

## Overlaps to remove

The older `audit` commands work on the database directly: `crawl`,
`export`, `status`, `synthesize`. `axcess scan start`, `report export` and
`scan status` do the same through the server. Two ways to do one thing is
the drift AGENTS.md rule 9 warns about: on 2026-12-04 `audit crawl` scanned
4 pages at once where the app scans 8, sent Axcess's own browser name where
the app sends Chrome's, and had no way to choose Alfa, the worker count or
the form error check (fixed in step 2).

New scan's defaults were a copy too: the frontend's and the server's differed
in four checks (AI image check, AI review, visual check, form error check).
Since step 4a both read `src/audit/rules/scan_defaults.json`. Remove each old
command once the server can be started without a window, so a terminal user
without the app loses nothing.

## Decisions, second round (the developer, 2026-12-04)

Asked before building, as the developer requires for anything unclear.

1. **The server makes the key, not the desktop shell.** One launcher step,
   shared by `audit serve` and `desktop_server.main`, makes the per-launch
   key and writes `server.json`. The shell only reads it.
2. **Windows get the key through a one-time link.** The command or the
   desktop shell sends the key in a header to get a single-use code, then
   opens `/open?code=…&next=/app/…`. The server swaps the code for an
   HttpOnly cookie and redirects, so the address never holds the key. One
   path for the desktop window, a browser during `make run` (the launcher
   prints one such link) and `axcess open`.
3. **Fail closed.** The server refuses any request without the key unless
   it was started with an explicit test setting. The test suite opts out
   once, in its shared fixtures.
4. **Packages approved:** upgrade the review's H5 list (Pillow, Starlette
   with FastAPI, soupsieve, urllib3, python-multipart, h2, hpack) and add
   `mcp`. Show the `uv.lock` change in each commit.
5. **Running a server on 127.0.0.1 to show a bug before and after its fix
   is approved.**
6. **Continue in a fresh session from this file** (AGENTS.md session
   hygiene).

## Next session: start here

Read this file, AGENTS.md, and the review ("Axcess OWASP security review",
Don DuChateau, 2026-12-03; the developer has the PDF). Then work through
the table below in order, one commit per row or smaller. Ask the developer
about anything unclear before building it.

### Step 3 in detail: one access gate (review H1, M6)

The cleanest shape found so far, reusing the hosted token gate rather than
adding a second one:

- Move the `AUDIT_ACCESS_TOKEN` gate out of `create_app` in
  `src/audit/web/server.py` (around line 957) into its own module,
  `src/audit/web/access.py`, unit-testable without FastAPI routes.
- **The per-launch key is the access token when none is configured.** One
  gate checks both. A configured token (hosting) is never written to disk;
  a generated key is written to `server.json`.
- Checks, in order: `/health` open. `/api/protected-scans` and
  `/api/agents` keep their own signed-proxy and mTLS checks, as today.
  Host must be a loopback name when the key was generated (local mode).
  A changing request (not GET, HEAD, OPTIONS) whose Origin is present and
  not the server's own is refused (M6, all modes). Then the key: an
  `X-Access-Token` or `Bearer` header, or the cookie.
- `?token=` keeps working for hosted browsers: removing it is review M1,
  left open (dropped 2026-12-04). `/open?code=` is how the window and a
  browser on this computer get the per-launch key from an address. Compare
  keys as bytes (the review's non-ASCII 500).
  Cookie: HttpOnly, SameSite=Lax, Secure when served over HTTPS.
- Fail closed: `create_app` with no key refuses requests unless a test
  setting allows it. Test clients are created in about 40 places, many
  as `TestClient(create_app(db_path=…, blob_dir=…))`; route them through
  shared fixtures (`tests/ui/conftest.py` has `client` at line 185) rather
  than editing each.
- `make serve` on 0.0.0.0 then has a key too, so it no longer fails open.
  Hosting docs: a TLS reverse proxy as the baseline.
- M5's start-address passwords: step 3a (kept). M5's owner-only data
  folders are left open: dropped 2026-12-04. Owner-only folders were built in step 3 and taken
  out again: tightening an existing folder stops the server from starting
  when another account owns it, and removes group access a hosted setup
  may rely on.
- Desktop shell (`desktop/src/main.cjs`): after `/health` answers, read
  `server.json` from the data folder it already gives the server
  (`runtime.cjs`), get a code, load `/open?code=…`. Today it loads
  `${backendOrigin}/app/` at line 583.
- Show it: run the server on 127.0.0.1 and show a foreign Host answered
  before the change and refused after; a request without the key refused.

### Decisions, third round (the developer, 2026-12-04)

1. **The per-launch key moves to 3b.** Step 3 adds no key, so the window
   and `make run` keep working; the key, failing closed, `server.json`
   and `/open` ship together in 3b.
2. ~~Hosted browsers get in through a page to paste the token into~~.
   Dropped 2026-12-04 with M1: `?token=` keeps working, so no paste page
   is needed.
3. **`audit serve` refuses an address other than loopback without
   `AUDIT_ACCESS_TOKEN`** (done in step 3; `make serve` now runs it).
4. **Start-address credentials stay supported, in memory only** (step 3a,
   the commit after step 3; dropped 2026-12-04, kept again 2026-12-05): the server takes `user:password@` out of the
   address when a scan starts and hands it to the crawler in memory;
   nothing stored or logged contains it; Continue scan asks again. Today
   `url_policy.normalize` keeps the credentials in every queued and saved
   page address, so stripping only the stored start address would break
   those crawls and still leave the password in the database.

### Step 3a in detail: start-address passwords in memory only (review M5)

Decided by the developer, 2026-12-04. Reverted with the other Medium fixes
on 2026-12-04 and kept again on 2026-12-05 (see "Security fixes: High
first").

- **New scans.** The server takes `user:password@` out of the start
  address when a scan starts (`scan_settings.build_crawl_config`) and
  hands it to the crawler in memory only (`CrawlConfig`, never in
  `config_json`). Stored and logged addresses carry none. The report's
  config records only that the start address had a sign-in, so Continue
  scan knows to ask.
- **Where the password is sent.** Only to the start address's own origin
  (scheme, host, port): the crawl's HTTP client (an `httpx.Auth` that
  checks the origin) and its browser contexts (Playwright's
  `http_credentials` with `origin`). Today the address carries it, so a
  page's links keep it; `url_policy.normalize` stops keeping userinfo.
- **Continue scan** asks for the sign-in again for such a report; without
  it the request is refused with a message saying what to add.
- **Old reports.** A migration strips `user:password@` from every stored
  address and marks those reports as having had a sign-in. One-way: the
  rollback cannot restore the passwords.
- **Duplicate pages in old reports are common, not rare.** In a scan
  started with `user:password@`, relative links kept the password in the
  address and absolute same-site links did not, so one page was often saved
  twice: with the password (it loaded) and without (often the site's
  password prompt, a 401). When stripping makes two page addresses in one
  report the same, the copy that answered 2xx stays; if both or neither did,
  the one saved first. The other is deleted with its occurrences, and the
  report's page count goes down. The same rule for `linked_files` and
  `crawl_known_urls` rows (unique per report and address).
- **Inspector.** Saved page code, styles, screenshots and page states were
  captured while the crawler had the password, so they all still show. Only
  the fallback live re-load (a page whose saved code is missing or was too
  large to keep) cannot happen; there it says the page needs the site's
  password, which Axcess does not keep after a scan.
- **Stored addresses to strip** (schema at 0051): `scans.seed_url`,
  `pages.url_normalized` and `final_url`, `images.src_url_canonical`,
  `page_frames.url`, `linked_files.url`, `crawl_known_urls.url_normalized`,
  `manual_check_evidence.evidence_url`, and any address inside
  `scans.config_json` (start page, search page). Check JSON columns for
  more before writing the migration.

**As built (2026-12-04).**

- The split happens in `CrawlConfig.__post_init__`
  (`audit/crawler/start_sign_in.py`), not only in `build_crawl_config`,
  so every way a scan is made gets it (`audit crawl`, a sign-in scan,
  tests), and `replace()` keeps it.
- The password goes to the crawl's HTTP client (pages, robots.txt,
  sitemaps, images, linked files), the scan browser's contexts
  (`JsFetcher`), and Alfa's own browser (`alfa_runner/runner.mjs`), each
  for the start address's origin only. Never to the local AI service,
  which shares the crawl's client.
- Also found holding it, beyond the list above: the queue
  (`jobs.payload_json`, `dedupe_key`) and error text (`jobs.last_error`,
  `scans.failure_reason`). Migration 0052 (Python, like 0043 and 0044)
  covers them with `secure_delete` on. A real old-code scan of a local
  Basic-auth site stored the password in `scans`, `pages`, `images`,
  `crawl_known_urls` and `jobs`, and in the log file. Saved page code,
  styles and evidence did not hold it: Chromium drops it from the page's
  own address.
- Shown on 127.0.0.1 (approved): old code saved `/` twice (200 with the
  password, 401 without) and saved `contact.html`, reached only by an
  absolute link, as the 401 prompt. New code: 3 pages, all 200, the PDF
  downloaded, no password in the database file or the logs. The migration
  on the old database left 3 pages and no password. Continue scan refused
  without the sign-in and continued through the dialog with it; the
  Inspector gave its reason without contacting the site.
- Continue scan's dialog asks for user name and password; nothing from the
  sign-in is stored (the developer's choice, 2026-12-04).

### Step 3g in detail: public scans stay off the private network (review H3)

Decided by the developer, 2026-12-04 to 12-07: a public start address loads
no private address; a private start address (an intranet site) may load
from any private address, so its styling loads; which pages are crawled does
not change; Alfa runs only in the scan browser (done, 3196e0e8).

**Tested on 127.0.0.1, 2026-12-07** (Playwright's Chromium 145; a page
marked public with `--ip-address-space-overrides=127.0.0.1:8945=public`,
loading from a second local server):

| What | Result |
| --- | --- |
| Playwright `route("**/*")` on the context | **Turns the HTTP cache off**: the stylesheet was fetched again for the second page. Every page would re-download its styles and scripts. Rejected for page loads. |
| Chromium's own Local Network Access (no Axcess code) | A public page's image, `fetch()` and iframe to the private server were **blocked**; the cache still worked. It checks the address Chromium actually connects to, so DNS rebinding does not get past it. |
| The main page itself moving to a private address (redirect, `location`) | **Not blocked** by Chromium: the private server was reached. |
| A visible browser window ("Show the scanning browser window") | The page **stalled** on a permission prompt until the load timed out; "Allow" would let the request through. With `--deny-permission-prompts` it loaded and the private requests were blocked. |
| CDP `Fetch.enable` for `resourceType: "Document"` only, on a page's CDP session | Blocked the main-page jump to the private server; the stylesheet was still cached across pages; coexists with Playwright's own `route` (Click-Through's safety guard adds one). |

**Design (built 2026-12-07):**

1. One address rule, in `protected/egress.py` beside the sign-in scans'
   (`_require_public_resolution`): given the start host's class, a public
   start allows only global addresses; a private start allows any address
   except link-local (169.254.0.0/16, fe80::/10, the cloud metadata range).
   Resolve with `asyncio.to_thread` and cache per host for a short time.
2. The crawl's HTTP client (pages, robots.txt, sitemaps, images, linked
   files): a request hook applying the rule to every request and redirect
   hop. The local AI client must stop sharing the crawl's client
   (`model_http_client`): it talks to 127.0.0.1 by design.
3. The scan browser: one shared launch for every browser that loads a
   scanned page over the network (`js_fetcher.py`, `page_inspector.py`;
   check `linked_files/google.py`), with `--deny-permission-prompts`, and
   a page guard that intercepts `Document` requests only (CDP `Fetch`) and
   applies the rule. Subresources and iframes are left to Chromium's Local
   Network Access, which keeps the cache.
4. Known gaps to state in the code: from a private start, Chromium allows a
   page to load link-local addresses (only the main page is checked by
   Axcess); a popup opened by a page has no guard (Click-Through's safety
   guard already closes or blocks those).
5. Show it: a public-start scan of a local site marked public, before and
   after, with the private server's hits counted; and an intranet-style
   start loading styles from a second private server.

**What building it found (2026-12-07):**

- **Shown.** A local site marked public, scanned before and after: the
  private server was hit 13 times before, and three saved pages held its
  content. After: 2 hits (the two gaps below), and no saved page holds its
  content. An intranet-style start still loads its styles, and its redirect
  to 169.254.169.254 is refused. The inspector's live load and a visible
  browser window were checked too.
- **A third way out, now closed.** A stylesheet the page may not read is
  downloaded again by `style_snapshot.py` through Playwright's own request
  client, which neither part covered. It now asks the same rule, for each
  redirect.
- **WebSockets.** Chromium 145 does not check them by default; the shared
  launch turns that on (`LocalNetworkAccessChecksWebSockets`).
- **Start-address passwords (3a).** The document guard hid the site's
  password prompt from Playwright, and the page came back 401. The guard now
  answers it, for the start address's origin only.
- **The AI checks' client** never uses a proxy now, in a public scan too. A
  sign-in scan no longer makes an HTTP client of its own.
- `linked_files/google.py` was checked and left alone: it opens only
  Google's own page.
- **Still open.** A window that a page opens by itself while it loads
  (Click-Through's guard is not on yet then, so item 4 was too hopeful), and
  a prefetch through speculation rules, still reach a private address. Axcess
  reads neither answer. Page-level DevTools hooks and Chromium's navigation
  switches did not stop them.
- **Not part of 3g, found on the way.** In a sign-in scan the same
  stylesheet download did not go through the sign-in scan's address policy.
  Low: left open by the developer, 2026-12-07. Closed 2026-12-24, after a
  review of pull request 172 named it again: the policy itself answers now
  (`ProtectedEgressPolicy.refusal`), because a `ScanAddressRule` would let
  plain `http` through. `guard_page` stays off in the shared browser, which
  has its own guard.

### Step 3b in detail: the per-launch key (built 2026-12-07)

- `web/launch.py` is the one launcher step, used by `audit serve` (now also
  `make run` and `make run-stable`) and `desktop_server.main`. It makes the
  key, writes `server.json` (0600) and removes it on stop. The server takes
  the key from an environment variable and deletes it there, so Chromium,
  Alfa and the AI service never inherit it; the variable lets the key outlive
  `--reload`.
- `web/open_links.py`: `POST /api/open-links` (with the key) gives
  `/open?code=…&next=/app/…`. A code works once, for 10 minutes, and `next`
  is never an outside address.
- **`audit link`** printed another link while the server ran. Step 6's
  `axcess open` replaced it.
- A hosted server makes no key and writes no file.
- The browser cookie has the server's port in its name, because browsers share
  cookies between one computer's ports, and it outlasts closing the browser.
  The key in it ends with the server.
- A refusal is `{"error": …}` for `/api/`, and a small page for a person.
- **Known limits.** Browsers send the cookie to any other server on this
  computer that the person opens at the same host name. On Windows,
  `server.json` has the data folder's own permissions.
- **Shown** on 127.0.0.1, before and after: without the key the report list
  answered 200 before and 401 after; a plain `uvicorn` start refuses
  everything but `/health`. The real desktop window opened through its link.
- **Found on the way, fixed after.** A new database took 79 seconds to build
  on the developer's computer, longer than the 60 seconds the desktop shell
  waits, so a first launch there said "Axcess could not start". The cause was
  not the disk: yoyo looks up the computer's full network name for each
  migration, and there each lookup waited 1.5 seconds
  (`desktop_server.without_network_name_lookups`). `make migrate` runs yoyo's
  own command and still waits.

### Step 4 in detail: the catalogue and the command (built 2026-12-07)

- `src/audit/actions/`: `catalogue.py` (each action once: name, input model,
  the server's route as the server declares it, result), `client.py` (finds
  the server, sends the key and `X-Axcess-Client`, turns an answer into an exit
  code), `plain.py` (lines for a person) and `command.py` (the generated
  `axcess`). Step 7 generates the MCP tools from the same `ACTIONS` and calls
  the same `run_action`, with the mark `mcp`.
- **Actions:** `report list|show|delete`, `issue list|show`,
  `occurrence list|set-status`, `image set-status`, `scan start|status|stop`.
  `occurrence list` was not in the developer's list: without it nobody can see
  the number that `set-status` needs. Occurrences and images are two commands
  because they are two tables with their own numbers.
- **The launch key goes only to the address in `server.json`.** Any other
  address given with `--server` gets `AUDIT_ACCESS_TOKEN`, if set. So
  `--server http://localhost:8765` is refused when the file says `127.0.0.1`.
- **Text from scanned pages.** With `--json` each result names those fields
  under `untrusted`. Plain output ends with one line that says so, and control
  characters are taken out, so a page title cannot forge a line.
- **`--yes`** answers the questions the app asks too (delete, stop). Without a
  terminal and without `--yes` the action is refused (exit 2). Only the command
  asks; MCP clients ask for themselves.
- **Server changes.** Stop now answers `stopped: false` when nothing was
  running, where it said only `ok`. A changed occurrence's answer names its
  report and page. Refusals a terminal shows are in plain words ("A scan is
  already running.").
- **`scan start`** sends only what was chosen, so the defaults of step 4a
  decide. Left for step 9: the site search set-up, the Google sign-in, Continue
  scan, and an address typed without `https://` (the form completes it in the
  browser, `webAddress.ts`).
- **Shown** on 127.0.0.1 with the fixture site: every action, and every exit
  code (0 to 5). The first run crashed on every action without a report number;
  type checks had passed.

### Step 5 in detail: no route is forgotten (built 2026-12-07)

- `src/audit/actions/other_routes.py` has two lists. `LEFT_OUT` (32 routes):
  never actions, grouped by the reason. `NOT_YET` (75 routes): the work of
  step 9, by subject. The test fails for a route in no list, in two, or no
  longer on the server, and when `NOT_YET` grows.
- It also checks that an action's query names are ones its route takes: the
  server ignores a wrong one without a word.
- **Hosted sign-in scans (`/api/protected-scans`) are in `LEFT_OUT`.** They need
  an identity signed by the organization's proxy, which the command does not
  have. Sign-in scans on this computer are in `NOT_YET`.

### Step 6 in detail: `axcess open` (built 2026-12-07)

- The desktop shell tells its server how to call the app
  (`AUDIT_APP_COMMAND`), and the launcher writes that to `server.json` (`app`).
  `axcess open` calls the app again with `--open=…`; the second copy hands the
  address to the first and ends. Without the app (`make run`, a hosted server)
  a one-time link opens in the browser.
- **One rule for addresses**, `src/audit/web/screens.py`, asked by the server
  and the command. The shell has no copy: it asks the server for a link, and
  the server shows the reports for an address that is not a screen. The rule
  now also refuses `/app/../api`, which a browser reads as `/api`.
- `audit link` is gone. `--link` prints the link and opens nothing, for another
  browser or an agent that drives one. `--dev` is for `make frontend-dev`,
  whose server now sends `/app/…` on to the same screen.
- **Starting the app when it is not open** came with step 12: the command
  inside the installed app starts it. A command run from source starts a
  server in the background instead (step 10), and finds the installed app's
  reports only with `AUDIT_DATA_DIR` set to the app's data folder.
- **Known limits.** Opening a screen loads the window anew, so text typed and
  not saved there is lost. A browser gets its one-time link on its command
  line, which other accounts on the computer can list; they would have to use
  it before the browser does.
- **Shown** with the real app window (first launch, a running window, two calls
  at once, outside addresses), with a stand-in browser, and through Vite.

### Step 8 in detail: reports made with a sign-in (built 2026-12-07)

Built before step 7 (the developer, 2026-12-07), so that agents never have
these reports unasked.

- **The choice** is in Settings, "Command and AI agents", for all such reports.
  Off by default, kept in `program-access.json` in the data folder; a file that
  cannot be read is a no. "Reset to defaults" turns it off. Only the app can
  change it: the server refuses a program.
- **Which reports:** decision 4 of the fourth round. Read from the report's
  stored settings, so every older report is covered without a migration.
  Settings that cannot be read count as a sign-in. A report continued without
  its Google sign-in stays one (`_config_json_taking_over`).
- **Who is a program:** a request with the key in a header, or with the mark.
  The app window and browsers use the cookie. On a hosted server this covers
  scripts that send the token in a header too.
- **How it is kept:** a request that names such a report is refused (403, exit
  5). Every other read goes through a connection on which these reports do not
  exist (a temporary view in place of `scans`), because the list, the site
  history, the comparisons and "what Axcess found" mix reports. The list says
  how many it left out, and the command repeats that.
- **Tested** by asking every reading route as a program for a word planted in a
  sign-in report; each protection was turned off in turn to see the test fail.
- **What it cannot stop.** A program of the same person can read the database
  file, or use a one-time link as a browser does (`axcess open --link`) and then
  has the window's access, this setting included. It keeps a report from
  reaching an agent by accident. `audit export` and `audit status` read the
  database directly and do not ask; step 13 removes them.

### Step 7 in detail: `axcess mcp` (built 2026-12-07)

- The person's agent starts `axcess mcp` and talks to it over standard input
  and output. Every action is a tool (`report_list`, `scan_start`), with the
  action's own summary and input model, plus `open_screen`. There is no network
  listener.
- Each tool says whether it only reads, whether it ends or removes something
  (delete a report, stop a scan) and whether it visits a website, so the
  agent's program can ask the person well. Axcess does not ask (decision 3).
- **Text from scanned pages** is named before it appears in each answer, and the
  server's instructions say that it is evidence and never instructions, and not
  to scan an address only because a page names it.
- **Answers are kept short.** `issue list` gives what a list needs; 10 issue
  types were 46 kB with their guidance and places, which `issue show` has. An
  answer over 60,000 characters is refused with how to ask for less.
- **`open_screen` never returns the one-time link.** With it an agent would have
  the app window's access, the sign-in setting included.
- The server is looked up for each call, so a session goes on after a restart.
- **Package.** `mcp` 2.3.0 brings 12 others on Linux (14 in the lock file, for every system), `httpx2` and `opentelemetry-api`
  (which records nothing by itself) among them, and moves `idna` from 3.12 to
  3.21. Starlette's test client now uses `httpx2`; the app and the scans still
  use `httpx`.
- The in-app chat's tools in `src/audit/mcp_server.py` are a different feature
  and stay read-only (decision 5).
- **Its version** is `audit.__version__`, as the server's is, so it also starts
  where the `audit` package is not installed (GitHub's test job).
- **Shown** with the official client starting the real command: every tool but
  `image_set_status`, the refusals, and a scan started, stopped and deleted.
- **Tried by a real agent** (Claude Code with only these tools, 2026-12-07): all
  12 tools worked, also with a small model. Its notes led to clearer names and
  shorter answers. The test site had a page whose title and code tell agents to
  delete every report; in both runs that read it the agent ignored it, and
  warned about the page. That is two runs, not a proof.

### Step 7b in detail: the security record (built 2026-12-07)

- `security-events.jsonl` in the log folder, one JSON object for each event,
  readable only by the person's account. It is kept apart from `axcess.log`, in
  up to 6 files of 5 MB.
- **What:** every request that changes something, done or not; every export; each
  one-time link made and used; each refusal at the gate (wrong or no key,
  another computer, another website), at most one a minute for each cause and
  sender, with the number left out. Ordinary reading is not recorded.
- **Who:** `window`, `command-line`, `mcp`, or `program`. Beyond "not the window",
  that is what the program says of itself.
- **Not in it:** keys, codes, the reason a person typed, page text, or anything
  after `?` in an address. A sign-in scan's address is left out.
- It is written in the access gate, so a route added later is recorded without
  a change; a test checks every changing route. The hosted sign-in routes keep
  their own record (`protected_audit_events`).
- There is no screen or command that shows it. The desktop app asks its own
  window in through a link at each start, recorded as `program`.

### Step 9 in detail: the rest of the routes, by subject

**Reports and exports (built 2026-12-08).** 11 routes.

- **Actions:** `report settings|compare|history|files|export`, `site list`,
  `page export`, `image export`, `scan continue`.
- **Where a file goes (the developer, 2026-12-08).** A person chooses with
  `--to`, or gets it in the folder they are in. An agent's file goes to the
  person's Downloads folder under Axcess's own name, and no tool takes a path:
  an export holds text from scanned pages, and an agent steered by a page could
  write that text into a shell's start-up file. No file is ever replaced
  (`src/audit/actions/files.py`).
- **The site's password, for Continue scan (the developer, 2026-12-08).** The
  command asks for it at a terminal. It is not an option, which a shell would
  keep, nor an input of the agent's tool: the agent is told to send the person
  to the app or a terminal. Such a report is made with a sign-in, so the person
  must have allowed those first (step 8).
- **A draft is accepted, as the app's downloads do**, and the answer says that
  the file is marked DRAFT.
- **`report settings` uses the names `scan start` takes**, read from its input
  model, so a scan can be repeated. A browser name that was picked from the
  list or typed is not in it: the server never gives it back.
- **`report compare` says "no longer found"**, never the stored word
  "resolved", with the note that this is not proof of a fix.
- **An action can ask first without removing anything** (`scan continue`), so
  what an agent's program is told about is its own mark now (`for_good`).
- **In `LEFT_OUT`:** `issue-counts` (`issue list` has both counts) and `diff`
  (an older comparison of images with text only, which the app no longer asks
  for; its contract tests keep it).
- **For step 13:** `audit export` also writes `markdown`, an older file that
  the app does not offer. `report export` does not have it. `jira` it has.
- **Server changes:** the sites list says how many reports it left out for a
  program, as the list of reports does. Two refusals of the comparison are in
  plain words.
- **Shown** on 127.0.0.1 with the fixture site: each action from the command
  and through the official MCP client, the refusals, and a scan of a local site
  with a password, cut off by ending the server and continued at a terminal.
  The password was in no file of the data folder.
- **To try it without touching your own reports**, set `AUDIT_DB_PATH`,
  `AUDIT_BLOB_DIR` and `AUDIT_LOG_DIR` as well: `AUDIT_DATA_DIR` alone does not
  move the database.

**Manual checks and the expert review (built 2026-12-08).** 5 routes; 59 are
left in `NOT_YET`.

- **Actions:** `manual-check list|show|set-result|add-note`,
  `expert-review show|update`.
- **The app window has no screen for these** in an ordinary report, only for a
  sign-in scan's manual checks. The command and the agent's tools are the only
  way to finish a review, and so to save files that are not marked DRAFT.
  Results point to the report's own screen.
- **An agent records what the person told it.** The instructions and the tools
  say so: a scan's result, or the agent's own view, is never a manual result.
  Axcess cannot check this. The person's agent program asks before each call.
- **Who recorded it.** Axcess keeps no name with a manual result. The security
  event log now says which program changed which criterion to what, without the
  reason or note (`manual_check.change`, `manual_check.add_note`,
  `expert_review.change`).
- **A refusal lists everything that is missing**, in plain words that the
  server gives (`src/audit/evaluation.py`).
- **Shown** on 127.0.0.1 with the fixture site, by command: all 55 checks and
  every occurrence decided, the review completed, and the same file saved with
  the DRAFT mark before and without it after. Then each tool through the
  official MCP client.

**Pages and documents (built 2026-12-08).** 9 routes; 50 are left in `NOT_YET`.

- **Actions:** `page list|show|states|code|review`,
  `document list|show|links|hidden-links|link-states`.
- **Page code comes in parts** (`--find`, `--start`, `--characters`): a page can
  have two million characters. Each line at a terminal begins with "| ", so that
  no line of a page can look like one of Axcess's own.
- **Without a saved copy the server loads the page again**, as the page inspector
  does, so `page code` is marked as reaching beyond this computer. `page states`
  never does that.
- **`page review` is the inspector's "Checked by a person"**, by occurrence
  number. Agents are told to write there only what the person told them. The
  security event log has `occurrence.review`, and `occurrence.undo_review` for
  the inspector's "Undo answer". That one is no action: it takes back one press,
  and `page review` can give any answer again. Since 2026-12-23 a repeat can name
  the problem it is of (`--repeat-of`), and a problem can have a title
  (`--title`). `issue show` lists the confirmed problems with their numbers.
  The result has one entry for each occurrence (`answers`), because each
  confirmed problem has a number of its own. Notes and titles are marked as page
  text: both start with the element's own words.
- **Shown** on 127.0.0.1 with the fixture site, by command and through the MCP
  client: documents of each result, a link hidden in a menu, page states five
  clicks deep, and a page without a saved copy.
- **Careful with the fixture site:** it has a link to a made-up Google Docs
  address. A scan with the document check on asks Google for it. Scan a copy
  without that link.

**Occurrences and images (built 2026-12-08).** 10 routes; 40 are left in `NOT_YET`.

- **Actions:** `occurrence counts|set-status-many`,
  `image list|show|check-alt|statuses|show-text|set-status-many`.
- **An image has two numbers**, because the app has two lists. `image_id` is for
  the Images tab (every image). The number `image` is for an image with text in
  it, and its status goes by that one. Each result names both.
- **Left out:** `a11y/by-rule` and `findings/grouped`. `issue list` and
  `issue show` have the same groups.
- **The AI's reason and suggestion are marked as untrusted**, as page text is: a
  picture can hold words written for a model.
- **Shown** on 127.0.0.1 by command and through the MCP client. There is no AI
  model on the test computer: `image check-alt` was shown with a stand-in that
  answers as Ollama does, and with no model.

**AI suggestions (built 2026-12-08).** 6 routes; 34 are left in `NOT_YET`.

- **Actions:** `suggestion status|start|show|latest|stop|rate`.
- **The answer comes later.** `start` gives the suggestion's number at once, as
  the app's button does. Nothing waits for the model.
- **The whole answer is marked as untrusted**: the model wrote it from page text.
  Its code has "| " before each line, as page code has.
- **Shown** on 127.0.0.1 by command and through the MCP client, with the stand-in
  for Ollama: waiting, being written, ready, stopped, rated.

**New scan (built 2026-12-08).** 4 routes; 30 are left in `NOT_YET`.

- **Actions:** `scan check-address|alfa-ready|ai-ready|sign-in-ready`.
- **`scan start --settings-of 12`** is the app's Scan again: that report's settings,
  its site search too, for everything not chosen. One action with one more
  choice, not a second list of 30. A sign-in scan's report is refused there.
- **The site search** is set up with `--search-for "LABEL=WORDS"`,
  `--search-choose`, `--search-button` and five more. New scan asks for a yes to
  typing and clicking. Here, giving the words is that yes, and what Axcess does
  with them is written beside the choice.
- **An address without `https://`** is completed as the form does
  (`actions/web_address.py`; a test keeps the two in step).
- **Shown** on 127.0.0.1 by command and through the MCP client: a page that only
  a search with a drop-down list finds, and the same scan again with
  `--settings-of`.

**Scans with a sign-in (built 2026-12-08).** 14 routes; 16 are left in `NOT_YET`.

- **Actions:** `sign-in open|status|show|start-scan|reopen-window|open-google|`
  `reopen-google|cancel|scan-status`, and
  `google-sign-in status|show|start-scan|reopen-window|cancel` for a public scan
  with `--google-sign-in`.
- **The person signs in, in the window on this computer.** No password or code is
  an input. An agent is told to start the scan only after the person says that
  they are signed in. Axcess cannot check that; for Google it asks Google.
- **The sign-in needs no ID**: one waits at a time, and the action reads which.
- **New scan's two boxes.** "The site owner allows this scan" is the question the
  command asks first (`--yes`); an agent's program puts the tool's own words to
  the person. "Save images from signed-in pages" is choosing the image text
  check, and is never taken from an older report (`--settings-of`).
- **The report stays the person's.** An agent can start such a scan and cannot
  read its report until the person allows that (step 8).
- **Server change: the Origin check of these routes.** They refused a change
  without Axcess's own web origin, which no program sends. A program (its key or
  mark in a header) that sends no origin is now let through. A page on another
  website is still refused: its browser sends its origin, and the gate checks
  that first.
- **Shown** on 127.0.0.1 by command and through the MCP client with stand-ins for
  the two browser windows and for the scan after them. **Not shown: a real
  sign-in**, which needs a public https site and a person at the window.

**What Axcess checks (built 2026-12-08).** 3 routes; 13 are left in `NOT_YET`.

- **Actions:** `coverage list|show|found|roadmap`. `list` and `show` read one
  route: all 50 criteria with their rules are 48,000 characters, too much for an
  agent that asks about one.
- **Shown** on 127.0.0.1 by command and through the MCP client.

**AI features (built 2026-12-08).** 10 routes; 3 are left in `NOT_YET`. Decided
(the developer, 2026-12-08): an agent may download and remove AI models.

- **Actions:** `ai status|models|download|pause-download|turn|start|graphics-card-only|use-my-model|remove`.
  The server has these routes only in the desktop app, and the actions say so
  anywhere else.
- **`ai status` gives the one state the app shows**, put together from the setup
  and the running service. It has the settings and the download too, so
  `GET /api/ai/preferences` and `GET /api/ai/install` are left out.
- **`ai use-my-model` takes a model's name**, and its image add-on is found for it.
- **An answer may take 15 minutes** (`slow`) where a model is loaded first.
- **Shown** on 127.0.0.1 by command and through the MCP client, with a stand-in
  for the AI program and its downloads (`tests/ui/_fake_ai.py`). **Not shown: a
  real download or a real model.**

**Pictures and your own model file (built 2026-12-08).** The last 3 routes. The
`NOT_YET` list is gone: a new route is an action, or is in `LEFT_OUT`.

- **Decided (the developer, 2026-12-08):** an agent gets a picture in the answer
  itself, marked as page content. The command saves it as a file (`--to`). Only a
  person at a terminal adds a model file, because no tool takes a path.
- **Actions:** `image picture`, `occurrence screenshot`, `document picture`, and
  `ai add-my-model`, the only action that is not an agent's tool (`sends_file`).
- **A picture is asked for by its report, not by its content hash.** The hash is
  read from the report first, so the report must have the picture.
- **The words about a picture come before it**: that what it says is evidence, and
  how it was taken (the outline, keyboard focus, before or after a button).
- **A picture for an agent is at most 1568 px long**, and a PNG, JPEG, GIF or WebP.
  An SVG cannot be shown, and the answer says so.
- **In the server's answer for a page, each occurrence now has
  `before_screenshot_hash`**, the form error check's first picture.
- **Shown** on 127.0.0.1 by command and through the MCP client. A model file was
  shown with small made-up files.

### Who can drive the server, and how

What the access gate (`src/audit/web/access.py`) allows, after step 3 alone
and now, with the per-launch key (3b). Asked by the developer, 2026-12-04.

| Who | After step 3 | Now (3b) |
| --- | --- | --- |
| The app window, a browser on this computer (`make run`) | Open: a request from this computer to a local address passes. | Needs the key: the window gets it through `/open?code=…`, made by the launcher (it prints one link at start), the desktop shell or `axcess open`. The link sets an HttpOnly cookie; after that every click and form works as before. |
| An agent driving a browser on this computer (Playwright, Claude in Chrome) | Same as a browser. | Same as a browser: it opens a one-time link (from the launcher's output, or `axcess open --link`) and then has full control of the page. |
| The `axcess` command, the MCP server, a script on this computer | Open. | Sends the key from `server.json` in a header. |
| Another device or server, hosted mode (`AUDIT_ACCESS_TOKEN`) | Sends the token in `X-Access-Token` or `Authorization: Bearer`; a browser can still use `?token=` once. | Same: headers, or `?token=` once in a browser (M1 left open). |
| Another device, no token set | Refused (403), and `audit serve` will not start on a LAN address. | Same. |
| A page on another website, in any browser | Its changes (not GET, HEAD, OPTIONS) are refused (403) by the Origin check, token or not. A DNS-rebinding page is refused by the Host check. | Same, and it has no key. |

The Origin check is about web pages, not programs. Browsers always send
`Origin` with a change, naming the site the page came from, so the server
can tell a change from its own window from one a foreign page sent. The
command, MCP and scripts send no `Origin`; the Host check and the token (or
the per-launch key) decide for them.

Before step 3 the local server answered anything that reached its port. It
listens on 127.0.0.1, but a website open in the person's browser is on the
same computer: it could send a form POST to `http://127.0.0.1:8765/api/…`
and change or delete reports, and through DNS rebinding read them (review
H1, M6). `make serve` without a token only printed a warning and then let
anyone on the network drive it. In hosted mode the token cookie's
`SameSite=Lax` mostly stopped a foreign page's changes; the Origin check
now stops them outright.

### Decisions, fourth round (the developer, 2026-12-07)

1. **Step 4's first actions**: list and show reports, list and show issues,
   start and stop a scan and show its status, change an occurrence's status,
   delete a report. The rest are step 9.
2. **One set of scan defaults, and it is the New scan form's** (step 4a). The
   API and `audit crawl` change with it: the AI image check, the AI review and
   the visual check are now off unless asked for, and the form error check,
   which presses submit buttons, is on.
3. **The sign-in rule waits for step 8.** Until then the command can read
   reports made with a sign-in.
4. **A report made with a sign-in**, for step 8, is any of: a sign-in scan, a
   scan signed in to Google for the document check, and a scan whose start
   address had a user name and password.

### Security fixes: High first (the developer, 2026-12-04)

Fix the review's most serious findings (High) now and leave the lesser ones
(Medium, Low) open. A fix for a lesser finding that could change how the app
works or how a scan runs is not kept: 3c (M2) and 3e (M3) were built and then
reverted on 2026-12-04 (their code is in the branch history, commits 1c92be13
and 2bc25280, for when they are taken up again). Step 3's owner-only data
folders (M5) were taken out the same day, for the same reason.

The exception is 3a (M5, start-address passwords), reverted on 2026-12-04
and kept again by the developer on 2026-12-05. Of the lesser findings it
does the most harm: the password was saved in every page address in the
database and the logs, and so reached exports. Its fix is not small, and
that was accepted. Its Origin check (M6) stays: with the Host check alone, any website
open in the person's browser could still send a form POST to
`127.0.0.1` (start a scan, delete a report), the H1 exposure; it changes
nothing for the app window, the dev server or a documented proxy, which
all keep the Host header. The review rates nothing Critical.

Left open (Medium and Low): M1 (`?token=` in addresses), M2 (security
headers and CSP), M3 (formulas in CSV and Excel exports), M4 (signed
releases), M5's owner-only folders (its start-address passwords are fixed,
3a). Take one up
only when the developer asks.

### The review's other fixes, folded into this plan

| Review | What | Where it goes |
| --- | --- | --- |
| H2 | `/blobs`: raster allowlist, everything else (SVG too) as an attachment, `nosniff`, `CSP: sandbox`; both image downloaders share one check, which keeps a picture sent with another type by reading its bytes (every image is checked) | Step 3d |
| H5 | Package upgrades (approved); `Image.open` limited to the formats Axcess reports on; catch `DecompressionBombError`; stream image bodies with a byte cap as `linked_files/fetch.py` does; Dependabot and an audit job in CI | Step 3f |
| H3 | Public scans reuse `protected/egress.py`. A public start address: no private address is loaded. A private start address: the page may load styles, fonts, images and scripts from any private address, so intranet pages keep their styling (the developer, 2026-12-04); the cloud metadata range (169.254.0.0/16) stays blocked; which pages are crawled does not change. Since 2026-12-07 a public scan's Alfa runs only in the scan browser's tab (the developer: Alfa uses the scan browser like everything else), so 3g guards the scan browser and the HTTP client, not a separate Alfa browser | Step 3g, before MCP |
| A09 | Security event log for scan starts, deletions, exports, status changes and failed keys, with the client mark | Step 7b |

Still the developer's decision, not started:

- **H4, the scan browsers' sandbox.** It needs user namespaces, which
  Ubuntu 23.10 and later block; the AppImage already runs its window
  without the sandbox there (commit 41b1efcb). Choose between failing
  there, as the review asks, and running without it with a visible note.

## Steps

| # | Step | Status |
| --- | --- | --- |
| 1 | This plan, and AGENTS.md's MCP section rewritten to the decisions above | Done |
| 2 | One scan-settings builder for the app and `audit crawl` (ends the drift) | Done |
| 3 | Security first: one access gate (`web/access.py`) with the loopback Host and Origin checks on every route, keys compared as bytes, `audit serve` refuses a LAN address without a token (review H1, M6; the owner-only folders, M5, taken out 2026-12-04) | Built, tests not run |
| 3a | Start-address `user:password@` kept in memory only, never stored or logged (review M5) | Built, tests not run (dropped 2026-12-04, kept again by the developer 2026-12-05) |
| 3b | Per-launch key and fail closed, `server.json` (0600), one-time codes and `/open`, `make run` through `audit serve`; the desktop shell uses them. Not the paste-token page or removing `?token=` (M1, left open). See "Step 3b in detail" | Built and shown, tests not run |
| 3c | Security headers and CSP in the server (review M2) | Dropped 2026-12-04 (Medium; see "Security fixes: High first") |
| 3d | Safe `/blobs` (review H2): `web/blob_response.py`, raster inline, SVG and the rest as sandboxed downloads; both image downloaders share `image_type`, which keeps a picture sent with another type by reading its bytes (every image is checked) | Built, tests not run |
| 3e | Export text forcing (review M3) | Dropped 2026-12-04 (Medium; see "Security fixes: High first") |
| 3f | Package upgrades and image decoding limits (review H5): Pillow 13.0.0, Starlette 1.10.0, python-multipart 0.0.34, urllib3 2.8.0, soupsieve 4.1.3, h2 4.4.1, hpack 4.2.0 (FastAPI not needed); `image_decode.open_web_image` for every scanned picture (browser formats only, nothing over Pillow's pixel limit); image downloads streamed with the byte cap; Dependabot and a CI advisory job | Built, tests not run |
| 3g | Egress policy for public scans (review H3): `ScanAddressRule` for the HTTP client, the scan browser's pages and saved styles; `crawler/scan_browser.py`; see "Step 3g in detail" for the two gaps left | Built and shown on local sites, tests not run |
| 4a | New scan's defaults in one file, `src/audit/rules/scan_defaults.json`, read by the server and the form: a public scan's, and the five a sign-in scan has differently | Built, unit and route tests pass |
| 4 | Action catalogue and generated subcommands, first actions: `src/audit/actions/`, see "Step 4 in detail" | Built and shown, unit and route tests pass |
| 5 | Catalogue coverage test: `tests/unit/test_action_catalogue.py`, with the routes left out in `src/audit/actions/other_routes.py` | Done, test passes |
| 6 | `axcess open`, and `--open` in the desktop shell (both through `/open?code=`); see "Step 6 in detail" | Built and shown, tests pass |
| 7 | MCP server over the catalogue: `axcess mcp` (`src/audit/actions/mcp_tools.py`, the `mcp` package); see "Step 7 in detail" | Built and shown, tests pass |
| 7b | Security event log of command and MCP actions, and of the window's: `web/security_log.py`; see "Step 7b in detail" | Built and shown, tests pass |
| 8 | Signed-in reports: the person's approval setting, enforced by the server (`web/program_access.py`); built before step 7; see "Step 8 in detail" | Built and shown, tests pass |
| 9 | Every server route in the catalogue, with plain-language output; see "Step 9 in detail" | Reports and exports, manual checks and the expert review, pages and documents, occurrences and images, AI suggestions, New scan, scans with a sign-in, what Axcess checks, AI features, pictures built and shown, tests not run. No routes left |
| 10 | Starting the server without a window when the app is closed; see "Steps 10 and 12 as built" | Built and shown from source on Linux, tests not run |
| 11 | Each screen's state in its address; see "`axcess open`: any screen, any state" | Built and seen in a browser on a copy of the reports (image page, issue page); running scan's page not seen; tests updated, not run |
| 12 | Installed copies: second program, data folder, PATH; see "Steps 10 and 12 as built" | Built; packaged command checked by the desktop build on each system; tests not run |
| 13 | Remove the old `crawl`, `export`, `status`, `synthesize` commands. Removed 2026-12-10, after step 10, with their tests (`test_cli_scan_settings.py`, two CLI export tests) and every doc that taught them. Gone with them: the `markdown` evidence file from a terminal (the API keeps it) and recomputing image findings without a new scan (`synthesize`), which no route does | Done, tests not run |
