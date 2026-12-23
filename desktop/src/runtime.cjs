const fs = require("node:fs");
const path = require("node:path");

// Chromium renders at 1.2^level, so half-steps are about 10% a press, close
// to a browser's own zoom ladder. The bounds are Chromium's usable range
// rather than arbitrary: past them the page stops reflowing usefully.
const ZOOM_STEP = 0.5;
const MIN_ZOOM_LEVEL = -6;
const MAX_ZOOM_LEVEL = 9;

function isAxcessUrl(candidate, origin) {
  try {
    const parsed = new URL(candidate);
    return parsed.origin === origin && parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function isSafeExternalUrl(candidate) {
  try {
    const parsed = new URL(candidate);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

/**
 * The Content-Security-Policy applied to every response from the local backend.
 *
 * The Page inspector shows a scanned page's captured markup in a `srcdoc`
 * iframe, and a `srcdoc` document *inherits* the embedding document's policy —
 * it cannot be given a looser one of its own. So whatever the capture needs to
 * render has to be permitted here, on the app's own policy.
 *
 * The capture is given the scanned page's URL as `<base href>` so its relative
 * stylesheets, fonts and images resolve against the site they came from. That
 * requires `base-uri` to accept an arbitrary scanned origin, and the three
 * fetch directives to accept that site's subresources; with `base-uri 'none'`
 * the `<base>` is dropped silently and the page renders completely unstyled.
 * Loading those subresources from the live site is the inspector's documented
 * behavior, and matches how the browser build (which sets no CSP) behaves.
 *
 * `script-src 'self'` is the boundary that matters and is deliberately NOT
 * relaxed: the capture's own scripts never run, enforced both here and by the
 * iframe's `sandbox` (which withholds `allow-scripts`). `object-src`,
 * `connect-src` and `form-action` stay locked down too, so the untrusted
 * markup can style itself but cannot execute, embed, phone home or submit
 * anything.
 *
 * Framing is `'self'` both ways (`frame-src` and `frame-ancestors`), not
 * `'none'`, since 2026-10-29: Compare reports shows two reports side by side,
 * each one of Axcess's own pages in an `<iframe>` (routes/CompareReports.tsx in
 * the web app). Only Axcess's own origin may frame Axcess, so a page from any
 * other origin still cannot frame it, and clickjacking from other sites stays
 * blocked. Axcess may frame only its own pages, so a scanned site still cannot
 * be framed by the app.
 *
 * The Page inspector stays safe with `frame-src 'self'`. Its `srcdoc` frame
 * carries `sandbox="allow-same-origin"`, without `allow-scripts`
 * (src/audit/web/frontend/src/routes/Inspector.tsx). A frame nested in a
 * sandboxed frame inherits its sandbox, so if captured markup holds an
 * `<iframe>` that loads an Axcess page (the one origin `'self'` now admits),
 * that page cannot run any script: it shows only the app's static HTML,
 * an empty page, and does nothing. Relative frame addresses in a capture resolve against the scanned
 * site through its `<base href>`, another origin, which `frame-src` refuses.
 */
function contentSecurityPolicy() {
  return [
    "default-src 'self'",
    "script-src 'self'",
    // 'unsafe-inline' covers the inspector's inline highlight styles; http:/https:
    // cover the scanned page's own stylesheets.
    "style-src 'self' 'unsafe-inline' http: https:",
    "img-src 'self' data: blob: http: https:",
    "font-src 'self' data: http: https:",
    "connect-src 'self'",
    "object-src 'none'",
    // Compare reports frames Axcess's own pages (see above). A `srcdoc`
    // frame is not subject to frame-src, so the inspector works either way.
    "frame-src 'self'",
    // Must admit the scanned page's origin for the inspector's <base href>.
    "base-uri 'self' http: https:",
    "form-action 'self'",
    // Only Axcess's own Compare reports page may frame Axcess.
    "frame-ancestors 'self'",
  ].join("; ");
}

/**
 * The folder that makes a copy of Axcess portable, beside Axcess.exe.
 * The Windows zip ships with it; the installer does not.
 */
const PORTABLE_DATA_FOLDER = "Axcess data";

/**
 * Where a portable copy keeps everything (reports, settings, logs, the
 * browser profile, temporary files), or null for a copy that keeps them in
 * the user's profile (%APPDATA%\Axcess). A copy is portable when the
 * folder exists beside its executable, so moving the whole folder moves
 * Axcess with its reports, and deleting the data folder turns a zip copy
 * back into an ordinary one. Windows only for now.
 */
function portableDataDir({ execPath, platform, exists }) {
  if (platform !== "win32") return null;
  const folder = path.join(path.dirname(execPath), PORTABLE_DATA_FOLDER);
  return exists(folder) ? folder : null;
}

/** The folder inside appData that holds this app's own folder. */
const APP_FOLDER = "Axcess";

/**
 * The folder Electron calls appData, where programs keep a person's
 * settings: %APPDATA% on Windows, ~/Library/Application Support on macOS,
 * $XDG_CONFIG_HOME or ~/.config on Linux. Electron's own rule, written out
 * here because one program that needs it is not the app window: the `axcess`
 * command inside the installed app runs this file as plain Node
 * (command-environment.cjs), where Electron's `app.getPath` does not exist.
 * The window uses this function too (desktopPaths), so both always agree.
 */
function appDataDir({ platform, env, home }) {
  if (platform === "win32") return env.APPDATA || path.join(home, "AppData", "Roaming");
  if (platform === "darwin") return path.join(home, "Library", "Application Support");
  const configured = env.XDG_CONFIG_HOME;
  return configured && path.isAbsolute(configured) ? configured : path.join(home, ".config");
}

/**
 * Where this copy of Axcess keeps everything (`userData`), and the portable
 * folder when it is a portable copy. The one rule for the window, its server
 * and the `axcess` command (plan step 12: "That rule moves to one place both
 * can read, not a copy"). Portable copies are only packaged ones.
 */
function desktopPaths({ platform, env, home, execPath, packaged, exists }) {
  const portable = packaged ? portableDataDir({ execPath, platform, exists }) : null;
  return {
    userData: portable || path.join(appDataDir({ platform, env, home }), APP_FOLDER),
    portable,
  };
}

/**
 * Everything a server of this installed app needs: where its data is and the
 * environment it runs with. Used by the window for the server it starts
 * (main.cjs) and by `axcess-server --background`, which the `axcess` command
 * starts when the app is closed (command-environment.cjs,
 * audit/installed_app.py), so both servers find the same reports, browser
 * and OCR. `execPath` is the app's own program; `appImage` is the AppImage
 * file on Linux, when the app is one.
 */
function serverEnvironment({
  platform,
  env,
  home,
  execPath,
  resourcesPath,
  packaged,
  appPath,
  appImage,
  exists,
}) {
  const { userData, portable } = desktopPaths({ platform, env, home, execPath, packaged, exists });
  const environment = desktopEnvironment({
    userDataPath: userData,
    electronExecutable: execPath,
    resourcesPath,
    packaged,
    command: appCommand({ execPath, appPath, packaged, appImage }),
    inherited: env,
  });
  if (portable) {
    // A portable copy keeps its temporary files in its own folder too.
    environment.TEMP = path.join(portable, PORTABLE_TEMPORARY_FOLDER);
    environment.TMP = environment.TEMP;
  }
  return { userData, portable, environment };
}

/** The portable folder's temporary files, for the window and its server. */
const PORTABLE_TEMPORARY_FOLDER = "temporary files";

/**
 * How this Windows copy gets a new version: "installer" when Setup
 * installed it (its uninstaller is beside it) and electron-updater can
 * install in place, "download" for any other copy (the zip), which is
 * offered the new zip instead. Running Setup from a zip copy would install
 * a second Axcess elsewhere and leave this one as it was.
 */
function windowsUpdateMethod({ execPath, exists }) {
  return exists(path.join(path.dirname(execPath), "Uninstall Axcess.exe")) ? "installer" : "download";
}

/**
 * How `axcess open` calls this app again, to move its window: the AppImage
 * file itself (its contents are mounted only while it runs), the packaged
 * program, or Electron with this folder when run from source.
 */
function appCommand({ execPath, appPath, packaged, appImage }) {
  if (!packaged) return [execPath, appPath];
  return [appImage || execPath];
}

/**
 * The screen asked for with `--open=/scans/12`, or null. Not checked here: the
 * backend makes the link that is opened, and takes only the app's own screens
 * (audit/web/screens.py), so the rule is in one place.
 */
function requestedScreen(argv) {
  const option = argv.findLast((value) => value.startsWith("--open="));
  return option ? option.slice("--open=".length) || null : null;
}

function desktopEnvironment({
  userDataPath,
  electronExecutable,
  resourcesPath,
  packaged,
  command = [],
  inherited = process.env,
}) {
  const dataRoot = path.join(userDataPath, "data");
  const ocrRoot = path.join(resourcesPath, "ocr-runtime");
  const environment = {
    AUDIT_DATA_DIR: dataRoot,
    AUDIT_DB_PATH: path.join(dataRoot, "audit.db"),
    AUDIT_BLOB_DIR: path.join(dataRoot, "blobs"),
    AUDIT_LOG_DIR: path.join(dataRoot, "logs"),
    AUDIT_ACCESS_TOKEN: "",
    AUDIT_NODE_EXECUTABLE: electronExecutable,
    AUDIT_NODE_RUN_AS_NODE: "1",
    // AI fix suggestions are on in the desktop app: one person on their own
    // computer, and each suggestion is asked for with a click and answered
    // by the private AI service on this computer. Without its models the
    // button explains what is missing and links to Settings > AI features;
    // nothing is downloaded until the person chooses to. Setting
    // This is the legacy/default value; the saved desktop on/off choice
    // takes precedence. A fresh installation starts with AI off.
    AUDIT_SUGGESTIONS_ENABLED: inherited.AUDIT_SUGGESTIONS_ENABLED || "true",
    // Turns on the Settings > AI features page. It downloads the AI models
    // only after the person chooses a size and selects Download.
    AUDIT_DESKTOP: "1",
    // Goes into server.json, for `axcess open` (audit/actions/window.py).
    AUDIT_APP_COMMAND: JSON.stringify(command),
    PYTHONUNBUFFERED: "1",
  };
  if (packaged) {
    environment.PLAYWRIGHT_BROWSERS_PATH = path.join(resourcesPath, "playwright-browsers");
    environment.TESSDATA_PREFIX = path.join(ocrRoot, "share", "tessdata");
    // The pinned llama.cpp builds the private AI service runs
    // (scripts/bundle-llama-server.py), so AI setup downloads only models.
    environment.AUDIT_LLAMA_SERVER_DIR = path.join(resourcesPath, "llama-runtime");
    environment.PATH = [path.join(ocrRoot, "bin"), process.env.PATH || ""]
      .filter(Boolean)
      .join(path.delimiter);
  }
  return environment;
}

/**
 * Which zoom action a keystroke asks for, or null when it asks for none.
 *
 * Electron's built-in View menu binds Zoom In to `CommandOrControl+Plus`,
 * which matches only the literal "+" character -- on most layouts Shift+=.
 * Zoom Out binds `CommandOrControl+-`, a key that exists on its own. So the
 * app zoomed out but never in, and `Ctrl+=`, which every browser accepts and
 * which is what the key is actually labelled on the keyboard, did nothing.
 *
 * Zoom is not a convenience here: WCAG 2.2 expects content to survive 200%
 * (SC 1.4.4), and an accessibility tool that cannot be enlarged is failing the
 * thing it measures.
 *
 * Matching is on the character rather than the accelerator, so every way a
 * keyboard can produce it counts: "=", "+", Shift+= and the numpad's own keys.
 */
function zoomActionFor(input) {
  if (!input || input.type !== "keyDown") return null;
  // Alt is left alone: Alt reveals the hidden menu bar, and Alt+key belongs
  // to it. Either Control or Command, so one rule covers every platform.
  if (input.alt || !(input.control || input.meta)) return null;
  const key = String(input.key ?? "");
  if (key === "=" || key === "+" || key === "Add") return "in";
  if (key === "-" || key === "_" || key === "Subtract") return "out";
  if (key === "0" || key === "Insert") return "reset";
  return null;
}

/**
 * Which way an app command moves through history, or null.
 *
 * The desktop window has no browser toolbar, so the mouse's back and forward
 * side buttons did nothing. Electron reports them as app commands on Windows
 * and Linux (``browser-backward`` / ``browser-forward``); every other app
 * command, media keys included, is left alone.
 */
function historyStepFor(command) {
  if (command === "browser-backward") return "back";
  if (command === "browser-forward") return "forward";
  return null;
}

/** Zoom level after applying `action`, clamped to roughly 30%-500%. */
function nextZoomLevel(current, action) {
  if (action === "reset") return 0;
  const step = action === "in" ? ZOOM_STEP : -ZOOM_STEP;
  const level = (Number.isFinite(current) ? current : 0) + step;
  return Math.max(MIN_ZOOM_LEVEL, Math.min(MAX_ZOOM_LEVEL, level));
}

/**
 * Keeps the most recent lines of the backend's output so a startup failure
 * can show what the sidecar actually said instead of a generic message.
 * Packaged builds have no terminal, so without this the reason is lost.
 *
 * Only the end of a very long line is kept, with "…" before it. The failure
 * page gets this text in its address, and output with no line breaks would
 * otherwise grow it, and the memory it takes, without end.
 */
class OutputTail {
  constructor(limit = 40, lineLimit = 2_000) {
    this.limit = limit;
    this.lineLimit = lineLimit;
    this.lines = [];
    this.partial = "";
  }

  push(chunk) {
    const text = this.partial + String(chunk);
    const parts = text.split(/\r?\n/);
    this.partial = this.shorten(parts.pop() || "");
    for (const line of parts) {
      if (line.trim() === "") continue;
      this.lines.push(this.shorten(line));
      if (this.lines.length > this.limit) this.lines.shift();
    }
  }

  shorten(line) {
    return line.length > this.lineLimit ? `…${line.slice(1 - this.lineLimit)}` : line;
  }

  text() {
    const lines = this.partial.trim() ? [...this.lines, this.partial] : this.lines;
    return lines.join("\n");
  }
}

/**
 * The details shown on the "could not start" page. The message is the
 * launcher's own diagnosis; the output is the backend's last lines, which is
 * where an import error, a missing bundled file, or a migration failure
 * actually appears.
 */
function startupFailureDetails({ error, backendOutput, exitCode, logPath, packaged }) {
  const parts = [];
  if (error && error.message) parts.push(error.message);
  if (typeof exitCode === "number") parts.push(`The local service exited with code ${exitCode}.`);
  else if (exitCode !== undefined && exitCode !== null) {
    parts.push(`The local service was stopped by signal ${exitCode}.`);
  }
  return {
    reason: parts.join(" ") || "The local service did not become ready.",
    output: backendOutput ? String(backendOutput).trim() : "",
    logPath: logPath || "",
    packaged: Boolean(packaged),
  };
}

/**
 * How long quitting waits for the backend to stop before killing it. Longer
 * than the backend's own deadline (SHUTDOWN_DEADLINE_S, 25 s, in
 * audit/desktop_server.py), so a backend that is slow to stop ends itself
 * first, after closing its scan browser.
 */
const BACKEND_STOP_TIMEOUT_MS = 30_000;

/**
 * Stop a child process and resolve once it has exited.
 *
 * The backend is asked to stop by closing its standard input: it was started
 * with --exit-with-parent, so the end of input starts its shutdown, which
 * stops a running scan and closes the scan browser first. Closing the pipe
 * works the same on every platform and reaches the backend through `uv run`
 * in development, where a signal would reach only `uv`. On Windows, kill()
 * ends a process at once with no cleanup, so it is the last resort
 * everywhere: used only when the child has not exited after `graceMs`.
 *
 * Resolves "exited" or "killed".
 */
function stopChildProcess(child, { graceMs = BACKEND_STOP_TIMEOUT_MS } = {}) {
  return new Promise((resolve) => {
    if (!child || child.exitCode !== null || child.signalCode !== null) {
      resolve("exited");
      return;
    }
    let killed = false;
    const timer = setTimeout(() => {
      killed = true;
      child.kill("SIGKILL");
    }, graceMs);
    child.once("exit", () => {
      clearTimeout(timer);
      resolve(killed ? "killed" : "exited");
    });
    if (child.stdin && !child.stdin.destroyed) {
      child.stdin.end();
    } else {
      // No pipe to close (started some other way): ask with a signal.
      child.kill("SIGTERM");
    }
  });
}

// The address that opens Axcess in this shell's window, let in with the key
// the backend made for this launch (audit.web.launch). The shell reads the key
// from server.json, asks for a one-time link with it and opens that, so the
// key itself is never in an address or on a command line.
// `next` is the screen to show; the backend shows the reports for one that is
// not the app's own.
async function windowAddress({
  origin,
  dataRoot,
  next = "/app/",
  readFile = fs.readFileSync,
  request = fetch,
}) {
  const server = JSON.parse(readFile(path.join(dataRoot, "server.json"), "utf8"));
  // Another backend's file: its key would be refused, and is not ours to send.
  if (server.address !== origin) {
    throw new Error("The Axcess backend's server.json names another address.");
  }
  const response = await request(`${origin}/api/open-links`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Access-Token": server.key },
    body: JSON.stringify({ next }),
  });
  if (!response.ok) {
    throw new Error(`The Axcess backend refused to open its window (error ${response.status}).`);
  }
  const address = new URL((await response.json()).path, origin).href;
  if (!isAxcessUrl(address, origin)) {
    throw new Error("The Axcess backend gave an address that is not its own.");
  }
  return address;
}

module.exports = {
  BACKEND_STOP_TIMEOUT_MS,
  MAX_ZOOM_LEVEL,
  PORTABLE_DATA_FOLDER,
  PORTABLE_TEMPORARY_FOLDER,
  MIN_ZOOM_LEVEL,
  ZOOM_STEP,
  OutputTail,
  appCommand,
  appDataDir,
  desktopPaths,
  contentSecurityPolicy,
  desktopEnvironment,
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
};
