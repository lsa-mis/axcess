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
- **Requests are marked** with `X-Axcess-Client: command-line` or `mcp`.
  The server uses the mark for decision 4 and for its record of actions
  (review item "no security event log"). The mark is not what grants
  access; the key is.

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
  the command. Data folders are made readable only by their owner (M5),
  which is what makes the key in `server.json` private.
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
- H2, H5, M1 to M4 do not depend on this plan and stay in the review's own
  order.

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

One more copy remains: New scan's defaults are in the frontend
(`PUBLIC_DEFAULTS`, `scanPolicy.ts`) and the server's fallbacks in
`scan_settings.new_scan_form`, and they differ in four checks (AI image
check, AI review, visual check, form error check). `axcess scan start`
needs one answer to "what does a scan do when I choose nothing". The
server should own the defaults and the form should read them from it. Remove each old
command once the server can be started without a window, so a terminal user
without the app loses nothing.

## Steps

| # | Step | Status |
| --- | --- | --- |
| 1 | This plan, and AGENTS.md's MCP section rewritten to the decisions above | Done |
| 2 | One scan-settings builder for the app and `audit crawl` (ends the drift) | Done |
| 3 | Security first: loopback Host and Origin guard on every route, per-launch key, owner-only data folders (review H1, M6, M5) | Not started |
| 3b | `server.json`, and the command's way to find the server with its key | Not started |
| 4 | Action catalogue and generated subcommands, first actions | Not started |
| 5 | Catalogue coverage test | Not started |
| 6 | `axcess open`, and `--open` in the desktop shell | Not started |
| 7 | MCP server over the catalogue (needs the `mcp` package: ask first; after the egress policy, review H3) | Not started |
| 7b | Security event log of command and MCP actions | Not started |
| 8 | Signed-in reports: the person's approval setting, enforced by the server | Not started |
| 9 | Every server route in the catalogue, with plain-language output | Not started |
| 10 | Starting the server without a window when the app is closed | Not started |
| 11 | Each screen's state in its address | Not started |
| 12 | Installed copies: second program, data folder, PATH | Not started |
| 13 | Remove the old `crawl`, `export`, `status`, `synthesize` commands | Not started |
