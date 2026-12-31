# Axcess desktop application

Axcess has an Electron desktop shell. The desktop application does not
duplicate the product UI. It starts
the existing FastAPI service on an unused loopback port and displays the same
React workbench in a sandboxed Electron window.

## User experience

- Opening Axcess prepares the local database and opens the workbench.
- On a fresh installation, Axcess first offers **Set up AI features** or
  **Continue without AI**. The choice is inside the app, not in the Mac disk
  image installer. Neither choice starts a download. Skipping leaves all
  model-based features off and keeps regular checks available.
- Scan evidence is stored in the operating system's application-data folder,
  never inside the installed application.
- Closing Axcess stops its private backend process. A backend the `axcess`
  command started while the app was closed is not the window's: the window
  uses it, and closing the window leaves it to stop by itself when unused
  (see "The `axcess` command in the installed app").
- `--open=/scans/12` shows that screen, on a first launch and on a second one.
  It is how `axcess open` moves the window (`src/audit/actions/window.py`). An
  address that is not a screen of the app shows the reports.
- A second launch focuses the existing window instead of starting a second
  database writer.
- Public and login/2FA scanning retain the same UI and browser behavior as the
  local web version.
- Alfa can use Electron's bundled Node runtime. Users do not need a separate
  Node installation in a packaged build.
- The installer includes the matching Playwright Chromium, Siteimprove Alfa
  packages, Tesseract executable, English OCR language data, and the AI
  program (llama.cpp `llama-server`, MIT licence) pinned in
  `src/audit/ai/catalog.json`. Users do not need Python, Node.js, Chromium,
  or Tesseract installed separately.
- The desktop app no longer installs or runs Ollama. Its private AI service
  is the included AI program (llama.cpp). The optional AI models are not silently
  downloaded. **Settings > AI features** (on because `desktopEnvironment`
  sets `AUDIT_DESKTOP=1`) checks memory, disk and graphics chip, and
  suggests a size: Small, Standard or Large. Only after the person selects
  the download button (**Download Small and turn AI on**, named for the size)
  does it download the AI models for that size
  (GGUF files) from Hugging Face. Each file is pinned to an exact version
  and checked against its SHA-256 before use.
- The AI models are all under the Apache 2.0 licence. Small, Standard and
  Large are PrismML's Ternary Bonsai 2 models (4B, 9B, 27B; weights of -1, 0
  or +1, file type Q2_0, which stock llama.cpp runs), each with its image
  add-on (mmproj Q8_0), so one model does both jobs. They run with their
  maker's non-thinking settings (temperature 0.7, top-p 0.8, top-k 20,
  presence penalty 1.5; min-p 0.05 for the 27B). Chosen 2026-11-17 from
  real-page trials (`docs/internal/model-trials-2026-11.md`); a setup saved
  before keeps its models under the size whose models it names. Extra large
  (Qwen2.5-Coder-14B with Qwen3-VL-8B, two models at once) was removed on
  2026-11-18; a setup saved under it asks for a new download.
- The private AI service runs in an operating-system sandbox with no
  internet access: Bubblewrap with no network on Linux (Bubblewrap must be
  installed, or AI does not start), and a deny-by-default `sandbox-exec`
  profile on macOS. Axcess talks to it through a private connection, a UNIX
  socket file in its data folder. Before starting, Axcess checks that
  outside connections are blocked; if that check fails, AI does not start.
  On Windows, it runs in an AppContainer with no network permission, started
  by a small sandbox program that comes with the app (Windows 10 version 1809
  or later; on older versions AI does not start, and saved results still
  work). Downloads run outside the sandbox.
  See
  [Set up AI features](ai-suggestions.md#set-up-ai-features-in-the-desktop-app).
- The service tries a graphics chip build first: Metal on Apple Silicon
  Macs, Vulkan on Linux and Windows. If it cannot load the models, Axcess
  uses the processor-only (CPU) build. There are no CUDA or ROCm builds.
  On macOS the sandbox allows only the Mac graphics driver and shader
  compiler, so models still run on the graphics chip (Metal).
- Settings and AI features show one AI state: not set up, off, starting,
  on, or stopped. **Start AI again** starts the private AI service without
  downloading anything. It shows only when AI is on and set up but its
  service has stopped. When the app opens with AI on, the service starts in the
  background; until it is ready, AI requests say it is not running.
  Model-assisted scan checks stay off for each new scan and report when the
  AI service is unavailable.
- An AI setup saved by an older version used a private copy of Ollama. It no
  longer runs: the person downloads the models again, and a successful
  download deletes the old private Ollama files. An older setup that uses
  the person's own Ollama keeps using it; Axcess does not start, stop or
  isolate that Ollama.
- **Settings > AI features** has **Turn AI off** and **Turn AI on**.
  Off stops the private AI service, blocks new model calls, and keeps the
  downloaded files and saved results. It never stops an Ollama you started
  yourself. Turning AI on starts the service again and reuses kept models;
  new scan AI checks still need a separate choice for each scan. Finish or
  stop a scan, finish or cancel waiting answers, and pause a download before
  changing the setting.
  Existing installations keep their setup without repeating the welcome.
  The saved desktop choice takes precedence over `AUDIT_SUGGESTIONS_ENABLED`.
  See
  [AI fix suggestions](ai-suggestions.md).

Typical data locations are:

| Operating system | Data root |
| --- | --- |
| macOS | `~/Library/Application Support/Axcess/data/` |
| Windows | `%APPDATA%/Axcess/data/` |
| Windows, portable zip | `Axcess data/data/`, beside `Axcess.exe` |
| Linux | `~/.config/Axcess/data/` |

### The Linux AppImage

`Axcess-<version>-Linux.AppImage` is the whole app in one file. The release
builds it on Ubuntu 22.04 (`build-linux` in `desktop-build.yml`), so it runs
on distributions with glibc 2.35 or newer: Ubuntu 22.04, Debian 12, Fedora
36 and later. Forge packages the app; `scripts/make-linux-appimage.cjs` has
electron-builder wrap it, and `verify-packaged.cjs` then runs the bundled
backend's checks. Tesseract is bundled by `scripts/bundle-tesseract-linux.sh`:
the real executable, every library it needs except glibc's, and English
data, behind a `bin/tesseract` wrapper that points it at its own libraries.

It uses electron-builder's static AppImage runtime (`toolsets.appimage` in
`electron-builder.config.cjs`), which needs no libfuse2. Its launcher keeps
Chromium's sandbox on, and turns it off only when user namespaces are
unavailable (`unshare -Ur true` fails), as on Ubuntu 23.10 and later, where
AppArmor restricts them; otherwise the app would not start there. That was
a deliberate choice: there, a saved copy of a scanned page opened in the
Page inspector is not isolated by the sandbox, and the Get started page
says so. A DEB package could install an AppArmor profile and keep the
sandbox on Ubuntu as well.

Data is in `~/.config/Axcess`, as for any Linux build. The AppImage
runtime's own `--appimage-portable-config` puts it in a folder beside the
file instead (`Axcess-<version>-Linux.AppImage.config`); Axcess needs no
code for that. Updates are offered as a download of the new AppImage
(`offerAppImageDownload` in `main.cjs`).

### The portable zip (Windows)

`Axcess-<version>-Windows-Portable.zip` is the same app without an
installer. It ships with a folder named `Axcess data` beside `Axcess.exe`,
and while that folder is there Axcess runs in portable mode
(`portableDataDir` in `desktop/src/runtime.cjs`): reports, stored images,
settings, logs, the browser profile, crash reports and temporary files
(`TEMP` and `TMP`, inherited by the backend, Playwright and Chromium) all
go into it, not into `%APPDATA%`. Moving the folder that holds both moves
Axcess with its reports. Deleting `Axcess data` makes the copy an ordinary
one that uses `%APPDATA%`.

What it cannot promise, and what the folder's `About this folder.txt`
tells people:

- Windows itself still records a little about any program it runs, such
  as recent apps and prefetch data.
- The reports database uses SQLite's WAL mode, which does not work on a
  network drive. A USB drive works, but unplugging it while Axcess is open
  can damage the database.
- Reports can hold screenshots of scanned pages, including pages behind a
  sign-in, so the folder needs the same care as those pages.

If Axcess cannot write to the folder (unzipped somewhere read-only), it
says so and stops, rather than writing to `%APPDATA%` after all. A zip copy
cannot update itself: its update dialog opens the new zip and says how to
move the `Axcess data` folder into it (`offerZipDownload` in `main.cjs`).
Only a copy with Setup's uninstaller beside it updates in place
(`windowsUpdateMethod`). A portable copy and an installed one can run at
the same time, each with its own reports.

### The `axcess` command in the installed app

Plan steps 10 and 12 (`docs/internal/command-line-and-agents-plan.md`).

- **Two programs.** `desktop/backend.spec` builds `axcess-server` (the window
  starts it) and `axcess`, a console program, in one folder,
  `resources/backend-dist/axcess-server/`. They share one copy of Python and
  its libraries.
- **One data folder.** The command uses the reports the window has. Where
  they are is decided in one place, `serverEnvironment` in
  `desktop/src/runtime.cjs`, which the window uses too. The command asks it
  by running the app's own program as plain Node
  (`ELECTRON_RUN_AS_NODE=1`, `src/command-environment.cjs`), which needs no
  display (`src/audit/installed_app.py`). A portable Windows copy's command
  uses its own "Axcess data" folder. `AUDIT_DATA_DIR` set by the person wins.
- **With the app closed.** A command or an agent's tool that finds no server
  starts `axcess-server --background` and waits for it
  (`src/audit/actions/background.py`). It has the window's environment, writes
  `server.json` and the launch key as the window's server does, and stops by
  itself after 30 minutes with no request and no scan, sign-in, AI answer or
  AI download in progress. Its output goes to `background-server.log` in the
  log folder. `axcess open` with the app closed starts the app itself.
- **One server per data folder.** A server holds `server.lock` in the data
  folder while it runs. A second one ends with exit code 75. The window reads
  that, and a `server.json` whose server answers, as "use the one that runs":
  it opens on it, asks `/health` every minute so it does not stop, and leaves
  it running when the window closes.
- **AppImage.** Its files exist only while it is mounted. The command and the
  server it starts each get their own mount (`--appimage-mount`, the
  `APPIMAGE_RUN_SCRIPT` in `installed_app.py`), so the server keeps working
  after the command ends.
- **In a terminal.** Settings, "Command and AI agents", "The axcess command in
  your terminal" (`src/audit/terminal_command.py`): on Linux a small script in
  `~/.local/bin`, on macOS one in `/usr/local/bin` (macOS asks for the
  password when that folder needs it), on Windows the command's folder in the
  person's own `Path`. It is one setting on every system, for the AppImage and
  the zip too, rather than an installer page. Moving or replacing the app
  (a new AppImage file) means turning it off and on again: the setting says
  so. Uninstalling on Windows leaves the `Path` entry, which then names a
  folder that is gone; Windows skips such entries.
- **For an agent.** `axcess mcp`, typed in a terminal, prints the line to give an
  agent, with this copy's full path.
- **Checked in each build.** `scripts/verify-packaged.cjs` runs the packaged
  command with a home folder of its own: `--help`, `report list` through a
  server it starts in the background, and an MCP handshake.

## Development

Install the desktop dependencies once:

```bash
make desktop-setup
```

Start the desktop shell against the source checkout:

```bash
make desktop-run
```

Electron chooses an available loopback port. It does not use or expose port
8765, and it does not enable the LAN-hosting access-token mode. The backend
makes a new key each time it starts and writes it to `server.json` in the data
folder. The shell reads it there and opens its window with a one-time link;
other programs without the key are refused.

Only one Axcess may run per user data folder. If an installed copy is already
open, `make desktop-run` (or a second installed copy) exits at once and brings
the running window forward instead of starting.

### "Axcess could not start"

The window shows this page when the local service exits, cannot be spawned,
or does not answer `/health` within 10 minutes (an update of a large database
can take minutes). The page prints the launcher's reason and the service's last lines of output. The full record is in the
launcher log, next to the service's own log:

| Platform | Log file |
| --- | --- |
| macOS | `~/Library/Application Support/Axcess/data/logs/launcher.log` |
| Windows | `%APPDATA%\Axcess\data\logs\launcher.log` |
| Linux | `~/.config/Axcess/data/logs/launcher.log` |

Every launch appends the exact backend command, the version, its output, and
its exit code, so the file also shows which build failed. A development
checkout usually fails because dependencies are missing; run
`make desktop-setup` and retry.

## Build a local installer

The release build has five layers:

1. Build the React application.
2. Install the pinned Alfa runner.
3. Bundle the Python backend with PyInstaller.
4. Bundle the matching Playwright Chromium and a relocatable Tesseract OCR
   runtime with English language data.
5. Package the app with Electron Forge and create the installer, then launch
   every bundled runtime from inside the finished application as a release
   gate. macOS gets a DMG from Forge. Windows gets an NSIS installer from
   electron-builder, which wraps Forge's packaged folder without changing it
   (`npm run make:windows`; see `desktop/electron-builder.config.cjs`).

The Windows installer is a standard setup wizard. It asks whether to install
only for the current user (the default, no administrator needed) or for
everyone on the computer, then shows the install folder and lets people
change it. A per-user install goes to
`%LOCALAPPDATA%\Programs\Axcess` by default. Uninstalling keeps scans,
because they live in `%APPDATA%\Axcess\data`. For managed deployment, the
installer runs silently with `/S`; add `/allusers` to install for every
account or `/D=<folder>` (last on the command line) to choose the folder.

Run:

```bash
make desktop-package
```

Outputs are written beneath `desktop/out/`. Builds are operating-system and
CPU specific, so create macOS builds on macOS, Windows builds on Windows, and
Linux builds on Linux.

The macOS disk image is created directly with the operating system's
`hdiutil`; Axcess does not use the currently vulnerable third-party ICNS image
parser in the Electron Forge DMG maker. The build copies the application with
macOS `ditto` so Electron framework symlinks remain relative, then mounts the
finished DMG and rejects it if any app link is absolute/broken or its nested
code-signature integrity fails.

## Desktop branding

Desktop builds use the existing navy-and-maize **Ax** identity, adapted as a
rounded, padded app icon with outlined letters (no installed font required).
The canonical desktop artwork is `desktop/assets/axcess.svg`.

Committed native assets cover the macOS application/Dock (`axcess.icns`),
Windows executable and Setup installer (`axcess.ico`), and Linux window,
AppImage and DEB/RPM launcher (`axcess.png`). The same mark appears on startup and error
screens, and in the macOS development Dock. Packaging verifies all assets
are present; ordinary builds do not require an icon-generation toolchain.

After editing the SVG, regenerate the assets from the repository root using
the project's installed Playwright Chromium and Pillow:

```bash
uv run python desktop/scripts/generate-icons.py
```

Review the generated PNG and run `make desktop-test` before committing all
four assets together. Regeneration runs locally without fetching any images
or fonts.

## Security boundary

The main window has Node integration disabled, context isolation and the
Chromium sandbox enabled, browser permission requests denied, and navigation
restricted to the exact random loopback origin. New-window links may open only
ordinary HTTP or HTTPS URLs in the system browser; file, shell, mail, and
custom protocols are rejected.

The Electron `RunAsNode` fuse remains enabled solely so the Python sidecar can
invoke the packaged Siteimprove Alfa runner using Electron's embedded Node
runtime. Node APIs are never exposed to the React renderer. Other high-risk
Node flags are fused off, and the packaged application is required to load
from its integrity-checked ASAR archive.

## Release work still required

Without signing credentials, the build produces preview installers: macOS
builds are ad-hoc signed (not Developer ID signed or notarized), and Windows
builds are unsigned. Before institutional rollout:

- configure Apple Developer ID signing and notarization;
- configure Windows Authenticode signing;
- sign the update channel so macOS can install updates in place (see
  below), or document managed-software deployment;
- run U-M security and privacy review on the packaged binaries;
- test installation, upgrade, rollback, database retention, and uninstall on
  each supported operating-system version.

Do not distribute these preview builds as a production U-M application.

## Update channel

Releases are published only by hand. Two workflows build the app:

- **Desktop test build** (`desktop-build.yml`) runs on every push to `main`
  that changes `desktop/**`, `src/**`, `pyproject.toml`, `uv.lock`, or the
  workflow file itself, on pull requests that change the desktop app or its
  build, and by hand. It makes the download files as workflow artifacts and
  never publishes them.
- **Desktop preview release** (`desktop-release.yml`) runs only when a person
  starts it on `main` from the Actions tab. It calls the test build for its
  builds, then publishes.

Each build takes the next version on the release line the team chose
(`config.releaseLine` in `desktop/package.json`, `0.2`): `0.2.0`, then
`0.2.1`, and so on (the git commit is recorded in the package's
`config.buildCommit`). A release run then publishes the four files people
download, the Windows installer's `.blockmap`, and the Windows update feed
`latest.yml` as GitHub Release `desktop-v0.2.1`. See
[Releases](internal/releases.md) for the full steps.

Each release holds one file per platform and the two files the Windows
updater reads, nothing else. The public site's download links open
`https://github.com/lsa-mis/axcess/releases/latest`, and a small script on
the page (`site/src/components/DownloadLink.astro`) points each at its file
there when the GitHub API answers. The ten
newest preview releases are kept; `https://github.com/lsa-mis/axcess/releases/latest`
always points at the most recent one and needs no GitHub sign-in. Workflow
artifacts are not a public download channel: GitHub requires a signed-in user
to fetch them and deletes them after 14 days.

Each time a packaged Axcess launches, it asks the GitHub API for the latest
release after the workbench has loaded, and compares it with its own version.
On macOS it also checks when the app is reopened with no window open. Once it
has offered an update, it does not check again until the app restarts.

Nothing happens offline, on a rate-limited response, or when the build is
current. When a newer build exists:

- **Windows** offers *Update now*. electron-updater reads `latest.yml` from
  the release's asset directory, downloads the installer it names (only the
  changed blocks when it still has the installed version's block map), and
  checks its SHA-512. *Restart now* runs the installer silently into the same
  folder and starts Axcess again; *Later* installs it when Axcess quits.
- **macOS** offers *Download*, which opens the new DMG in the browser. Apple's
  Squirrel.Mac updater refuses to update an app that is not Developer ID
  signed, so in-place installation on macOS waits for signing and
  notarization; once those are configured the same release assets serve it.

The check is skipped for unpackaged development runs and whenever
`AXCESS_DISABLE_UPDATE_CHECK=1` is set, which local packaged builds (always
version `0.2.0`) may want. Only HTTPS asset downloads under this repository's
releases are ever handed to the system browser.

For a release build on macOS, set `AXCESS_MAC_SIGN_IDENTITY` to the exact
Developer ID Application identity available in the build keychain. Without
that value, the build is intentionally ad-hoc signed for local testing and
does not enable hardened runtime; it cannot be treated as a distributable
institutional release.

For a warning-free direct download, configure notarization as well. Axcess
accepts any one of Electron Forge's supported credential strategies:

```bash
# Apple ID app-specific password
AXCESS_MAC_SIGN_IDENTITY="Developer ID Application: Organization (TEAMID)" \
APPLE_ID="developer@example.edu" \
APPLE_APP_SPECIFIC_PASSWORD="..." \
APPLE_TEAM_ID="TEAMID" \
AXCESS_REQUIRE_NOTARIZATION=1 \
make desktop-package

# Or a keychain profile created with `xcrun notarytool store-credentials`
AXCESS_MAC_SIGN_IDENTITY="Developer ID Application: Organization (TEAMID)" \
APPLE_NOTARY_KEYCHAIN_PROFILE="axcess-notary" \
AXCESS_REQUIRE_NOTARIZATION=1 \
make desktop-package
```

The build fails on partial credentials, on an Apple Development identity, or
when notarization is required but unavailable. Never commit Apple credentials
to this repository.
