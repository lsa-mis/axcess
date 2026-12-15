const { app, BrowserWindow, dialog, session, shell } = require("electron");

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const {
  OutputTail,
  contentSecurityPolicy,
  desktopPaths,
  historyStepFor,
  isAxcessUrl,
  isSafeExternalUrl,
  nextZoomLevel,
  portableDataDir,
  requestedScreen,
  serverEnvironment,
  windowAddress,
  windowsUpdateMethod,
  zoomActionFor,
  startupFailureDetails,
  stopChildProcess,
  PORTABLE_DATA_FOLDER,
  PORTABLE_TEMPORARY_FOLDER,
} = require("./runtime.cjs");
const {
  RELEASES_API_URL,
  describeRelease,
  displayVersion,
  isNewerRelease,
  isReleaseAssetUrl,
} = require("./updates.cjs");
const packageJson = require("../package.json");

// No macOS keychain prompt. Chromium asks the keychain for an "Axcess Safe
// Storage" key to encrypt saved cookies and passwords, and while the app is
// not signed by Apple, macOS asks people to allow that ("Axcess wants to use
// your confidential information"), again after updates. Axcess keeps nothing
// lasting there: the one cookie holds the key the backend made for this launch
// (windowAddress, runtime.cjs), which is useless once it stops and is in the
// owner-only server.json in the same folder anyway. The window keeps only
// display preferences in localStorage, and reports live in the backend's own
// database. The scan
// browsers already use a stand-in keychain (Playwright passes the same
// switch). Set before the app is ready, when Chromium reads its switches.
if (process.platform === "darwin") app.commandLine.appendSwitch("use-mock-keychain");

const STARTUP_TIMEOUT_MS = 60_000;
// audit.web.launch.ServerAlreadyRunningError.EXIT_CODE.
const SERVER_ALREADY_RUNNING = 75;
// How often this window tells a server it did not start that it is still
// used. Well inside the server's own wait before it stops when idle
// (BACKGROUND_IDLE_MINUTES in audit/installed_app.py).
const KEEP_ALIVE_MS = 60_000;
const HEALTH_POLL_MS = 200;
const UPDATE_FETCH_TIMEOUT_MS = 10_000;

// Portable mode (the Windows zip): with "Axcess data" beside Axcess.exe,
// everything Axcess writes goes there instead of %APPDATA%\Axcess: the
// reports and their images, settings, logs, the browser profile, crash
// reports, and temporary files (TEMP and TMP, which the backend, Playwright
// and Chromium inherit). Set before anything reads userData, the
// single-instance lock included, so a portable copy and an installed one
// each keep their own reports. Windows itself still records a few things
// about any program it runs (recent apps, prefetch).
// Where everything goes: the portable folder, or appData/Axcess. One rule
// for this window, its server and the `axcess` command (desktopPaths in
// runtime.cjs).
const { userData, portable: portableData } = desktopPaths({
  platform: process.platform,
  env: process.env,
  home: os.homedir(),
  execPath: process.execPath,
  packaged: app.isPackaged,
  exists: fs.existsSync,
});
app.setPath("userData", userData);
// A data folder Axcess cannot write to (unzipped somewhere read-only) stops
// it with a message, rather than quietly writing to %APPDATA% after all.
let portableDataUnwritable = null;
if (portableData) {
  app.setPath("crashDumps", path.join(portableData, "crash reports"));
  const temporary = path.join(portableData, PORTABLE_TEMPORARY_FOLDER);
  try {
    fs.mkdirSync(temporary, { recursive: true });
    fs.accessSync(portableData, fs.constants.W_OK);
    process.env.TEMP = temporary;
    process.env.TMP = temporary;
  } catch (error) {
    portableDataUnwritable = error;
  }
}
const repoRoot = path.resolve(__dirname, "../..");
const appIcon = path.join(__dirname, "../assets/axcess.png");
let mainWindow = null;
let backendProcess = null;
let backendOrigin = null;
// The server this window uses was already running, started by the `axcess`
// command while the app was closed (`axcess-server --background`). The window
// does not own it: quitting leaves it to end itself once nobody uses it.
let backendAdopted = false;
let adoptedKeepAlive = null;
let backendOutput = new OutputTail();
let backendExitCode = null;
// Backend output is copied into the launcher log only until /health answers;
// after that the service writes its own log and this one would just repeat it.
let backendReady = false;
const LAUNCHER_LOG_LIMIT = 1024 * 1024;
let quitting = false;
// Quit was asked for while the window was open: the window closes first, and
// quitting goes on once it has (see "before-quit").
let quitAfterWindow = false;
let updateOffered = false;
let failureShown = false;
// The screen to show next, from --open= (`axcess open`); null for the reports.
let screenToOpen = requestedScreen(process.argv);
// The backend is up and the window shows the app, so it can move at once.
let workbenchShown = false;

// Packaged builds have no terminal, so the launcher keeps its own log next to
// the backend's. This is the first place to look when Axcess "could not start".
function launcherLogPath() {
  return path.join(app.getPath("userData"), "data", "logs", "launcher.log");
}

function logLauncher(line) {
  const entry = `${new Date().toISOString()} ${line}\n`;
  if (!app.isPackaged) process.stderr.write(`[Axcess launcher] ${entry}`);
  try {
    fs.mkdirSync(path.dirname(launcherLogPath()), { recursive: true });
    fs.appendFileSync(launcherLogPath(), entry);
  } catch {
    // Logging must never be the reason startup fails.
  }
}

function findOpenPort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once("error", reject);
    server.listen({ host: "127.0.0.1", port: 0, exclusive: true }, () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 0;
      server.close((error) => (error ? reject(error) : resolve(port)));
    });
  });
}

function backendLaunch(port) {
  if (app.isPackaged) {
    const executable = process.platform === "win32" ? "axcess-server.exe" : "axcess-server";
    const command = path.join(
      process.resourcesPath,
      "backend-dist",
      "axcess-server",
      executable,
    );
    return {
      command,
      args: ["--host", "127.0.0.1", "--port", String(port), "--exit-with-parent"],
      cwd: path.dirname(command),
    };
  }

  const command = process.env.AXCESS_UV_EXECUTABLE || "uv";
  return {
    command,
    args: [
      "run",
      "python",
      "-m",
      "audit.desktop_server",
      "--host",
      "127.0.0.1",
      "--port",
      String(port),
      // Shut down when this shell's pipe to it closes: on quit, and also
      // when the shell crashes or is killed (stopBackend).
      "--exit-with-parent",
    ],
    cwd: repoRoot,
  };
}

function startBackend(port) {
  const launch = backendLaunch(port);
  if (app.isPackaged && !fs.existsSync(launch.command)) {
    throw new Error(`The packaged Axcess backend is missing: ${launch.command}`);
  }
  const env = {
    ...process.env,
    ...serverEnvironment({
      platform: process.platform,
      env: process.env,
      home: os.homedir(),
      execPath: process.execPath,
      resourcesPath: process.resourcesPath,
      packaged: app.isPackaged,
      appPath: app.getAppPath(),
      appImage: process.env.APPIMAGE,
      exists: fs.existsSync,
    }).environment,
  };
  backendOutput = new OutputTail();
  backendExitCode = null;
  backendReady = false;
  try {
    if (fs.statSync(launcherLogPath()).size > LAUNCHER_LOG_LIMIT) {
      fs.renameSync(launcherLogPath(), `${launcherLogPath()}.1`);
    }
  } catch {
    // No log yet, or it cannot be rotated; appending still works or is skipped.
  }
  logLauncher(
    `starting backend: ${launch.command} ${launch.args.join(" ")} (cwd ${launch.cwd}, ` +
      `version ${buildLabel()}, packaged ${app.isPackaged})`,
  );
  backendProcess = spawn(launch.command, launch.args, {
    cwd: launch.cwd,
    env,
    shell: false,
    windowsHide: true,
    // Standard input is a pipe this shell holds open for the backend's whole
    // life: closing it is how the backend is asked to stop (stopBackend).
    stdio: ["pipe", "pipe", "pipe"],
  });
  const relay = (chunk) => {
    backendOutput.push(chunk);
    if (!app.isPackaged) process.stderr.write(`[Axcess backend] ${chunk}`);
    if (backendReady) return;
    try {
      fs.appendFileSync(launcherLogPath(), String(chunk));
    } catch {
      // Best effort; the in-memory tail still feeds the error page.
    }
  };
  backendProcess.stdout.on("data", relay);
  backendProcess.stderr.on("data", relay);
  backendProcess.once("exit", (code, signal) => {
    backendProcess = null;
    backendExitCode = code === null ? signal : code;
    logLauncher(`backend exited: code ${code} signal ${signal}`);
    // 75: another server already uses this data folder; launch() uses it.
    if (!quitting && code !== 0 && code !== SERVER_ALREADY_RUNNING) {
      showStartupFailure(new Error("Axcess backend stopped unexpectedly."));
    }
  });
  backendProcess.once("error", (error) => {
    logLauncher(`backend could not be spawned: ${error.message}`);
    showStartupFailure(error);
  });
}

function healthCheck(origin) {
  return new Promise((resolve) => {
    const request = http.get(`${origin}/health`, { timeout: 1_000 }, (response) => {
      response.resume();
      resolve(response.statusCode === 200);
    });
    request.once("timeout", () => {
      request.destroy();
      resolve(false);
    });
    request.once("error", () => resolve(false));
  });
}

async function waitForBackend(origin) {
  const deadline = Date.now() + STARTUP_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (!backendProcess) throw new Error("Axcess backend stopped during startup.");
    if (await healthCheck(origin)) {
      backendReady = true;
      logLauncher(`backend ready at ${origin}`);
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, HEALTH_POLL_MS));
  }
  throw new Error(
    `Axcess took too long to start: ${origin}/health did not answer within ` +
      `${STARTUP_TIMEOUT_MS / 1000} seconds.`,
  );
}

function configureWindowSecurity(window) {
  session.defaultSession.setPermissionRequestHandler((_contents, _permission, callback) => {
    callback(false);
  });
  session.defaultSession.setPermissionCheckHandler(() => false);
  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    if (!backendOrigin || !isAxcessUrl(details.url, backendOrigin)) {
      callback({ responseHeaders: details.responseHeaders });
      return;
    }
    callback({
      responseHeaders: {
        ...details.responseHeaders,
        "Content-Security-Policy": [contentSecurityPolicy()],
      },
    });
  });

  window.webContents.on("will-navigate", (event, target) => {
    if (backendOrigin && isAxcessUrl(target, backendOrigin)) return;
    event.preventDefault();
    if (isSafeExternalUrl(target)) void shell.openExternal(target);
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (isSafeExternalUrl(url)) void shell.openExternal(url);
    return { action: "deny" };
  });
}

function createWindow() {
  const window = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 720,
    minHeight: 600,
    show: false,
    backgroundColor: "#f7f8fa",
    title: "Axcess",
    icon: appIcon,
    // Hide the File/Edit/View menu bar by default. `autoHideMenuBar` rather
    // than `Menu.setApplicationMenu(null)`: removing the menu outright would
    // also remove its accelerators, and a keyboard-only user would lose the
    // standard edit and window shortcuts. Hidden, the bar still appears on Alt
    // and every shortcut keeps working. No effect on macOS, where the menu
    // lives in the system bar and cannot be hidden per-window.
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webviewTag: false,
      spellcheck: true,
    },
  });
  configureWindowSecurity(window);
  // The View menu binds Zoom In to `CommandOrControl+Plus`, which matches only
  // a literal "+" -- Shift+= on most layouts -- while Zoom Out binds a key
  // that exists on its own. The app zoomed out but never in. Handling the
  // keystroke here catches every way a keyboard produces it, and
  // `preventDefault` also suppresses the menu's own accelerator, so the
  // remaining shortcuts cannot fire twice.
  window.webContents.on("before-input-event", (event, input) => {
    const action = zoomActionFor(input);
    if (!action) return;
    event.preventDefault();
    const contents = window.webContents;
    contents.setZoomLevel(nextZoomLevel(contents.getZoomLevel(), action));
  });
  // Mouse back/forward side buttons (Windows and Linux; see historyStepFor).
  // The app is a single-page app on browser history, so stepping the
  // window's history walks its routes. A two-finger touchpad swipe is
  // handled in the page itself (useSwipeNavigation), where it can tell a
  // swipe from scrolling a wide table sideways.
  window.on("app-command", (event, command) => {
    const step = historyStepFor(command);
    if (!step) return;
    event.preventDefault();
    const history = window.webContents.navigationHistory;
    if (step === "back" && history.canGoBack()) history.goBack();
    if (step === "forward" && history.canGoForward()) history.goForward();
  });
  // The page inspector asks before it is left with a review not saved yet
  // (beforeunload in UnsavedReviewsGuard, the app's only one). A browser
  // then asks "Leave site?" itself; Electron asks nothing and keeps the
  // page, so the window could not be closed, reloaded or quit at all. This
  // asks the page's own question, with the same two choices. "Stay on this
  // page" comes first and is the default and the Escape choice, as in the
  // page's dialog: the choice that loses nothing.
  window.webContents.on("will-prevent-unload", (event) => {
    const choice = dialog.showMessageBoxSync(window, {
      type: "question",
      buttons: ["Stay on this page", "Leave without saving"],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
      title: "Axcess",
      message: "Leave without saving your review?",
      detail: "A review on this page is not saved yet. If you leave, your changes to it are lost.",
    });
    if (choice === 1) {
      event.preventDefault();
      return;
    }
    quitAfterWindow = false;
  });
  window.once("ready-to-show", () => window.show());
  window.on("closed", () => {
    if (mainWindow === window) mainWindow = null;
    if (quitAfterWindow) app.quit();
  });
  return window;
}

function showStartupFailure(error) {
  const details = startupFailureDetails({
    error,
    backendOutput: backendOutput.text(),
    exitCode: backendExitCode,
    logPath: launcherLogPath(),
    packaged: app.isPackaged,
  });
  logLauncher(`startup failed: ${details.reason}`);
  // The backend's exit and the health-check timeout can both report the same
  // failure; the first one carries the useful detail, so keep it on screen.
  if (failureShown) return;
  failureShown = true;
  if (mainWindow && !mainWindow.isDestroyed()) {
    void mainWindow.loadFile(path.join(__dirname, "../static/error.html"), {
      query: {
        reason: details.reason,
        output: details.output,
        log: details.logPath,
        packaged: details.packaged ? "1" : "0",
      },
    });
  }
}

/**
 * Stop the backend and wait until it has exited, so nothing it started is
 * left running. Closing the app used to send one SIGTERM and exit at once;
 * a backend busy with a scan did not stop, and it and its scan browsers ran
 * on for hours after the window closed (2026-11-20). The backend now stops
 * its scan and closes the browser itself (audit/desktop_server.py); if it
 * has not exited after BACKEND_STOP_TIMEOUT_MS, it is killed.
 */
async function stopBackend() {
  const child = backendProcess;
  if (!child) return;
  const outcome = await stopChildProcess(child);
  logLauncher(`backend stopped: ${outcome}`);
  if (backendProcess === child) backendProcess = null;
}

function ownerWindow() {
  return mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
}

function buildLabel() {
  const commit = packageJson.config && packageJson.config.buildCommit;
  const version = displayVersion(app.getVersion());
  return commit ? `${version} (${String(commit).slice(0, 7)})` : version;
}

async function fetchLatestRelease() {
  const response = await fetch(RELEASES_API_URL, {
    headers: {
      Accept: "application/vnd.github+json",
      "User-Agent": `Axcess/${app.getVersion()}`,
    },
    signal: AbortSignal.timeout(UPDATE_FETCH_TIMEOUT_MS),
  });
  if (!response.ok) return null;
  return response.json();
}

// electron-updater downloads the NSIS installer named in the release's
// latest.yml and runs it silently into the folder Axcess is installed in;
// the user chooses when the restart that activates it happens. Loaded here,
// not at the top, because macOS never uses it.
async function offerWindowsUpdate(release) {
  const { response } = await dialog.showMessageBox(ownerWindow(), {
    type: "info",
    title: "Update available",
    message: `Axcess ${release.version} is available.`,
    detail:
      `You are running ${buildLabel()}. The update downloads in the background; ` +
      "Axcess only restarts when you choose to.",
    buttons: ["Update now", "Later"],
    defaultId: 0,
    cancelId: 1,
  });
  if (response !== 0) return;

  const { NsisUpdater } = require("electron-updater");
  const updater = new NsisUpdater({ provider: "generic", url: release.feedUrl });
  updater.once("update-downloaded", async () => {
    const { response: restart } = await dialog.showMessageBox(ownerWindow(), {
      type: "info",
      title: "Update ready",
      message: `Axcess ${release.version} is ready.`,
      detail:
        "Finish or stop any running scan first. Restart now to switch to the " +
        "new version, or it takes effect the next time Axcess starts.",
      buttons: ["Restart now", "Later"],
      defaultId: 0,
      cancelId: 1,
    });
    // Silent, and start Axcess again once the new version is in place.
    if (restart === 0) updater.quitAndInstall(true, true);
  });
  updater.once("error", (error) => {
    void dialog.showMessageBox(ownerWindow(), {
      type: "warning",
      title: "Update failed",
      message: "Axcess could not install the update.",
      detail: `${error.message}\n\nYou can download it from ${release.pageUrl} instead.`,
      buttons: ["OK"],
    });
  });
  // The check downloads the update as soon as it finds it (autoDownload).
  // A failure also reaches the "error" handler above, which tells the user.
  updater.checkForUpdates().catch(() => {});
}

// Squirrel.Mac refuses to update an app that is not Developer ID signed, and
// the preview build is ad-hoc signed, so macOS gets the disk image instead.
async function offerMacDownload(release) {
  const { response } = await dialog.showMessageBox(ownerWindow(), {
    type: "info",
    title: "Update available",
    message: `Axcess ${release.version} is available.`,
    detail:
      `You are running ${buildLabel()}. To install it: click Download and wait ` +
      "for the download to finish, quit Axcess, double-click the downloaded " +
      "file, drag Axcess to Applications, choose Replace, and re-run Axcess.\n\n" +
      "Until Axcess is officially launched, macOS may prevent you from running " +
      "it. To get past this, follow the steps at " +
      "https://lsa-mis.github.io/axcess/get-started/#first-launch",
    buttons: ["Download", "Later"],
    defaultId: 0,
    cancelId: 1,
  });
  if (response === 0 && isReleaseAssetUrl(release.dmgUrl)) {
    void shell.openExternal(release.dmgUrl);
  }
}

// A copy from the zip cannot update itself: electron-updater's installer
// would put a second Axcess somewhere else. The dialog opens the new zip
// and says how to move to it; in portable mode that means carrying the
// data folder over, or the new copy starts with no reports.
async function offerZipDownload(release) {
  const folder = path.dirname(process.execPath);
  const steps = portableData
    ? `To update: choose Download and wait for it to finish. Quit Axcess. ` +
      `Unzip the new version into a new folder. Then move the "${PORTABLE_DATA_FOLDER}" ` +
      `folder from this copy (${folder}) into the new folder, replacing the one there, ` +
      "so your reports come with you. Open Axcess.exe in the new folder."
    : "To update: choose Download and wait for it to finish. Quit Axcess. " +
      "Unzip the new version into a new folder and open Axcess.exe there. " +
      "Your reports are in your user folder, so the new copy finds them.";
  const { response } = await dialog.showMessageBox(ownerWindow(), {
    type: "info",
    title: "Update available",
    message: `Axcess ${release.version} is available.`,
    detail: `You are running ${buildLabel()}. ${steps}`,
    buttons: ["Download", "Later"],
    defaultId: 0,
    cancelId: 1,
  });
  if (response === 0 && isReleaseAssetUrl(release.zipUrl)) {
    void shell.openExternal(release.zipUrl);
  }
}

// An AppImage is one file; the new version replaces it. Browsers save
// downloads without permission to run, hence the step that allows it. The
// reports are in ~/.config/Axcess, so the new file finds them.
async function offerAppImageDownload(release) {
  const current = process.env.APPIMAGE ? ` (${process.env.APPIMAGE})` : "";
  const { response } = await dialog.showMessageBox(ownerWindow(), {
    type: "info",
    title: "Update available",
    message: `Axcess ${release.version} is available.`,
    detail:
      `You are running ${buildLabel()}. To update: choose Download and wait for it to ` +
      `finish. Quit Axcess. Put the new file where the old one is${current} and delete ` +
      "the old one. Allow the new file to run: in your file manager, open its " +
      "Properties and turn on \"Allow executing file as program\", or run " +
      "chmod +x on it. Then open it. Your reports stay where they are.",
    buttons: ["Download", "Later"],
    defaultId: 0,
    cancelId: 1,
  });
  if (response === 0 && isReleaseAssetUrl(release.appImageUrl)) {
    void shell.openExternal(release.appImageUrl);
  }
}

// Best-effort and silent: offline, rate-limited, or malformed responses just
// mean no prompt this launch. Runs after the workbench is showing so it never
// delays startup.
async function checkForUpdates() {
  if (!app.isPackaged || process.env.AXCESS_DISABLE_UPDATE_CHECK === "1" || updateOffered) return;
  let release = null;
  try {
    release = describeRelease(await fetchLatestRelease(), {
      platform: process.platform,
      arch: process.arch,
    });
  } catch {
    return;
  }
  if (!isNewerRelease(release, app.getVersion())) return;
  updateOffered = true;
  if (process.platform === "win32") {
    const method = windowsUpdateMethod({ execPath: process.execPath, exists: fs.existsSync });
    if (method === "installer" && release.feedUrl) await offerWindowsUpdate(release);
    else if (method === "download" && release.zipUrl) await offerZipDownload(release);
  } else if (process.platform === "darwin" && release.dmgUrl) {
    await offerMacDownload(release);
  } else if (process.platform === "linux" && release.appImageUrl) {
    await offerAppImageDownload(release);
  }
}

// The first launch: no database yet, so the backend creates it and brings it
// to the current schema, and the system checks the new app (Gatekeeper on
// macOS, Defender on Windows). All of that makes the wait longer, and the
// loading screen says so (static/loading.html, #first-launch). Checked once,
// before the backend starts; a later window in the same run is not a first.
let firstLaunch = null;
function isFirstLaunch() {
  if (firstLaunch === null) {
    firstLaunch = !fs.existsSync(path.join(app.getPath("userData"), "data", "audit.db"));
  }
  return firstLaunch;
}

// Shows the screen asked for, or the reports. One asked for while this one
// loads is shown after it.
async function showWorkbench() {
  workbenchShown = false;
  do {
    const next = screenToOpen || undefined;
    screenToOpen = null;
    const address = await windowAddress({
      origin: backendOrigin,
      dataRoot: path.join(app.getPath("userData"), "data"),
      next,
    });
    if (!mainWindow || mainWindow.isDestroyed()) return;
    await mainWindow.loadURL(address);
  } while (screenToOpen);
  workbenchShown = true;
}

// The server the `axcess` command started while the app was closed, when it
// still answers: this window uses it rather than start a second server on
// the same reports (one folder, one server: audit.web.launch). Its address
// comes from its server.json; windowAddress then proves its key works.
async function adoptRunningServer() {
  let running = null;
  try {
    const file = path.join(app.getPath("userData"), "data", "server.json");
    running = JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return false;
  }
  // Only a plain http server on this computer, as this window's own is.
  let address = null;
  try {
    address = new URL(running.address);
  } catch {
    return false;
  }
  if (address.protocol !== "http:" || !["127.0.0.1", "[::1]", "localhost"].includes(address.hostname)) {
    return false;
  }
  if (address.origin !== running.address) return false;
  if (!(await healthCheck(running.address))) return false;
  backendOrigin = running.address;
  backendAdopted = true;
  backendReady = true;
  logLauncher(`using the Axcess server already running at ${backendOrigin}`);
  // Each check is a request, which keeps the server from ending while this
  // window shows it. When it has gone, this window starts its own.
  clearInterval(adoptedKeepAlive);
  adoptedKeepAlive = setInterval(async () => {
    if (!backendAdopted || quitting) return;
    if (await healthCheck(backendOrigin)) return;
    logLauncher("the server this window used has stopped; starting a new one");
    clearInterval(adoptedKeepAlive);
    backendAdopted = false;
    backendOrigin = null;
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.destroy();
    mainWindow = null;
    void launch().catch((error) => showStartupFailure(error));
  }, KEEP_ALIVE_MS);
  return true;
}

// Starts this window's own server, or uses one that is already running.
async function connectBackend() {
  if (backendAdopted && (await healthCheck(backendOrigin))) return;
  if (backendProcess && backendOrigin) {
    await waitForBackend(backendOrigin);
    return;
  }
  backendAdopted = false;
  if (await adoptRunningServer()) return;
  const port = await findOpenPort();
  backendOrigin = `http://127.0.0.1:${port}`;
  startBackend(port);
  try {
    await waitForBackend(backendOrigin);
  } catch (error) {
    // Another server holds these reports: one the command started between
    // the check above and this start, or one still building a new database,
    // which answers only when it is done. Use it once it answers.
    if (backendExitCode !== SERVER_ALREADY_RUNNING) throw error;
    const deadline = Date.now() + STARTUP_TIMEOUT_MS;
    while (Date.now() < deadline) {
      if (await adoptRunningServer()) return;
      await new Promise((resolve) => setTimeout(resolve, HEALTH_POLL_MS));
    }
    throw new Error(
      "Another Axcess is using your reports and did not answer. Close it, or wait and open Axcess again.",
    );
  }
}

async function launch() {
  failureShown = false;
  workbenchShown = false;
  mainWindow = createWindow();
  // When the backend is already running (Dock click after closing the window),
  // /health answers before loading.html finishes. Navigating to the workbench
  // then aborts that load, and Electron rejects the *new* loadURL with the old
  // page's ERR_ABORTED (-3). Let the loading page settle first.
  const loadingShown = mainWindow
    .loadFile(path.join(__dirname, "../static/loading.html"), isFirstLaunch() ? { hash: "first-launch" } : {})
    .catch(() => {});
  await connectBackend();
  firstLaunch = false;
  await loadingShown;
  await showWorkbench();
  void checkForUpdates().catch(() => {});
}

if (portableDataUnwritable) {
  app.whenReady().then(() => {
    dialog.showErrorBox(
      "Axcess cannot save to its data folder",
      `Axcess keeps everything in "${portableData}", and it cannot write there ` +
        `(${portableDataUnwritable.message}).\n\nMove the Axcess folder to a place you can ` +
        "change, such as Documents or Desktop, and open it again.",
    );
    app.quit();
  });
} else if (!app.requestSingleInstanceLock({ open: screenToOpen })) {
  logLauncher("another Axcess is already running; handing this launch to it");
  app.quit();
} else {
  app.on("second-instance", (_event, _argv, _directory, asked) => {
    const screen = typeof asked?.open === "string" ? asked.open : null;
    if (screen) screenToOpen = screen;
    if (!mainWindow) {
      // macOS: the app can be open without a window.
      if (screen) void launch().catch((error) => showStartupFailure(error));
      return;
    }
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
    // While the app is still starting, launch() shows it.
    if (screen && workbenchShown) {
      void showWorkbench().catch((error) => {
        workbenchShown = true;
        logLauncher(`could not open the screen asked for: ${error.message}`);
      });
    }
  });

  app.whenReady().then(() => {
    // Electron's About panel would show the packaged semver (0.61.0); show
    // the version people see everywhere else, with the build's commit.
    app.setAboutPanelOptions({ applicationName: "Axcess", applicationVersion: buildLabel() });
    // Packaged macOS apps use the bundle's ICNS; brand the development Dock too.
    if (process.platform === "darwin" && !app.isPackaged) app.dock.setIcon(appIcon);
    return launch().catch((error) => showStartupFailure(error));
  });
  app.on("activate", () => {
    if (!mainWindow) void launch().catch((error) => showStartupFailure(error));
  });
  // Quitting closes the window first, while the server still runs: a page
  // with a review not saved yet asks before it goes (will-prevent-unload),
  // and "Stay on this page" must leave a window that still works. Once the
  // window has closed, quitting goes on.
  // Quitting waits for the backend to stop (stopBackend), then quits again.
  // A second quit while it waits (a second Cmd+Q) does not start another.
  let backendStopped = false;
  let stopping = null;
  app.on("before-quit", (event) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      event.preventDefault();
      quitAfterWindow = true;
      mainWindow.close();
      return;
    }
    quitting = true;
    if (backendStopped || !backendProcess) return;
    event.preventDefault();
    if (stopping) return;
    stopping = stopBackend().finally(() => {
      backendStopped = true;
      app.quit();
    });
  });
  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });
  process.on("uncaughtException", (error) => {
    dialog.showErrorBox("Axcess could not continue", error.message);
    app.quit();
  });
}
