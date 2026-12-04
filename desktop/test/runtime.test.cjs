const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {
  desktopEnvironment,
  historyStepFor,
  isAxcessUrl,
  isSafeExternalUrl,
  nextZoomLevel,
  portableDataDir,
  windowsUpdateMethod,
  zoomActionFor,
  MAX_ZOOM_LEVEL,
  MIN_ZOOM_LEVEL,
  ZOOM_STEP,
} = require("../src/runtime.cjs");

test("navigation remains on the exact loopback origin", () => {
  const origin = "http://127.0.0.1:43125";
  assert.equal(isAxcessUrl(`${origin}/app/scans/1`, origin), true);
  assert.equal(isAxcessUrl("http://127.0.0.1:43126/app/", origin), false);
  assert.equal(isAxcessUrl("https://127.0.0.1:43125/app/", origin), false);
  assert.equal(isAxcessUrl("javascript:alert(1)", origin), false);
});

test("only web URLs may leave the desktop shell", () => {
  assert.equal(isSafeExternalUrl("https://www.w3.org/WAI/"), true);
  assert.equal(isSafeExternalUrl("http://example.test/page"), true);
  assert.equal(isSafeExternalUrl("file:///etc/passwd"), false);
  assert.equal(isSafeExternalUrl("mailto:test@example.com"), false);
  assert.equal(isSafeExternalUrl("custom-protocol://payload"), false);
});

test("desktop evidence uses the operating system application-data directory", () => {
  const env = desktopEnvironment({
    userDataPath: path.join("tmp", "Axcess User"),
    electronExecutable: path.join("Applications", "Axcess"),
    resourcesPath: path.join("Applications", "Axcess Resources"),
    packaged: true,
    inherited: {},
  });
  assert.equal(env.AUDIT_DB_PATH, path.join("tmp", "Axcess User", "data", "audit.db"));
  assert.equal(env.AUDIT_ACCESS_TOKEN, "");
  assert.equal(env.AUDIT_SUGGESTIONS_ENABLED, "true");
  assert.equal(env.AUDIT_DESKTOP, "1");
  assert.equal(
    env.PLAYWRIGHT_BROWSERS_PATH,
    path.join("Applications", "Axcess Resources", "playwright-browsers"),
  );
  assert.equal(
    env.TESSDATA_PREFIX,
    path.join("Applications", "Axcess Resources", "ocr-runtime", "share", "tessdata"),
  );
  assert.ok(
    env.PATH.startsWith(
      path.join("Applications", "Axcess Resources", "ocr-runtime", "bin") + path.delimiter,
    ),
  );
  assert.equal(
    env.AUDIT_LLAMA_SERVER_DIR,
    path.join("Applications", "Axcess Resources", "llama-runtime"),
  );
});

test("Ctrl+= zooms in, which the View menu's accelerator never matched", () => {
  // `CommandOrControl+Plus` matches a literal "+", so the key labelled "+" on
  // the keyboard -- which reports as "=" until Shift is held -- did nothing,
  // while Ctrl+- worked because "-" is a key in its own right.
  for (const key of ["=", "+", "Add"]) {
    assert.equal(zoomActionFor({ type: "keyDown", control: true, key }), "in", key);
  }
  for (const key of ["-", "_", "Subtract"]) {
    assert.equal(zoomActionFor({ type: "keyDown", control: true, key }), "out", key);
  }
  assert.equal(zoomActionFor({ type: "keyDown", control: true, key: "0" }), "reset");
});

test("zoom follows Command on macOS and ignores Alt", () => {
  assert.equal(zoomActionFor({ type: "keyDown", meta: true, key: "=" }), "in");
  // Alt opens the hidden menu bar; Alt+key belongs to it, not to zoom.
  assert.equal(zoomActionFor({ type: "keyDown", control: true, alt: true, key: "=" }), null);
  // A bare keystroke must reach the page: "-" is ordinary typing.
  assert.equal(zoomActionFor({ type: "keyDown", key: "-" }), null);
  // Only the press, or one tap would zoom twice.
  assert.equal(zoomActionFor({ type: "keyUp", control: true, key: "=" }), null);
});

test("zoom steps stay inside a range the page can still reflow in", () => {
  assert.equal(nextZoomLevel(0, "in"), ZOOM_STEP);
  assert.equal(nextZoomLevel(0, "out"), -ZOOM_STEP);
  assert.equal(nextZoomLevel(4.5, "reset"), 0);
  assert.equal(nextZoomLevel(MAX_ZOOM_LEVEL, "in"), MAX_ZOOM_LEVEL, "clamped at the top");
  assert.equal(nextZoomLevel(MIN_ZOOM_LEVEL, "out"), MIN_ZOOM_LEVEL, "clamped at the bottom");
  // Chromium hands back NaN for a window that has gone away.
  assert.equal(nextZoomLevel(Number.NaN, "in"), ZOOM_STEP);
});

const { OutputTail, startupFailureDetails } = require("../src/runtime.cjs");

test("the output tail keeps the backend's last lines across chunk boundaries", () => {
  const tail = new OutputTail(3);
  tail.push("first\nsec");
  tail.push("ond\nthird\n");
  assert.equal(tail.text(), "first\nsecond\nthird");
  tail.push("fourth\n\n");
  assert.equal(tail.text(), "second\nthird\nfourth");
  tail.push("Traceback (most recent");
  assert.equal(tail.text(), "second\nthird\nfourth\nTraceback (most recent");
});

test("a startup failure reports the launcher's reason and the backend's output", () => {
  const details = startupFailureDetails({
    error: new Error("Axcess backend stopped unexpectedly."),
    backendOutput: "ModuleNotFoundError: No module named 'audit.analyzer'\n",
    exitCode: 1,
    logPath: "/tmp/launcher.log",
    packaged: true,
  });
  assert.equal(
    details.reason,
    "Axcess backend stopped unexpectedly. The local service exited with code 1.",
  );
  assert.equal(details.output, "ModuleNotFoundError: No module named 'audit.analyzer'");
  assert.equal(details.logPath, "/tmp/launcher.log");
  assert.equal(details.packaged, true);
});

test("a startup failure without detail keeps the generic message", () => {
  const details = startupFailureDetails({ backendOutput: "", exitCode: null });
  assert.equal(details.reason, "The local service did not become ready.");
  assert.equal(details.output, "");
  assert.equal(details.packaged, false);
});

test("a signal-killed backend is named as such", () => {
  const details = startupFailureDetails({ exitCode: "SIGKILL" });
  assert.equal(details.reason, "The local service was stopped by signal SIGKILL.");
});

test("mouse back/forward side buttons step through history, nothing else does", () => {
  assert.equal(historyStepFor("browser-backward"), "back");
  assert.equal(historyStepFor("browser-forward"), "forward");
  for (const command of ["media-play-pause", "browser-refresh", "volume-up", "", undefined]) {
    assert.equal(historyStepFor(command), null, String(command));
  }
});

test("a Windows copy with an Axcess data folder beside it is portable", () => {
  const exe = path.join("/portable", "Axcess", "Axcess.exe");
  const folder = path.join("/portable", "Axcess", "Axcess data");
  const has = (found) => (candidate) => candidate === found;
  assert.equal(portableDataDir({ execPath: exe, platform: "win32", exists: has(folder) }), folder);
  assert.equal(portableDataDir({ execPath: exe, platform: "win32", exists: () => false }), null);
  // Not yet on macOS or Linux, even with the folder there.
  assert.equal(portableDataDir({ execPath: exe, platform: "darwin", exists: has(folder) }), null);
});

test("only a copy Setup installed updates in place", () => {
  const exe = path.join("/Programs", "Axcess", "Axcess.exe");
  const uninstaller = path.join("/Programs", "Axcess", "Uninstall Axcess.exe");
  assert.equal(windowsUpdateMethod({ execPath: exe, exists: (p) => p === uninstaller }), "installer");
  assert.equal(windowsUpdateMethod({ execPath: exe, exists: () => false }), "download");
});


test("a person can turn AI suggestions off before starting the app", () => {
  const env = desktopEnvironment({
    userDataPath: "u",
    electronExecutable: "e",
    resourcesPath: "r",
    packaged: false,
    inherited: { AUDIT_SUGGESTIONS_ENABLED: "false" },
  });
  assert.equal(env.AUDIT_SUGGESTIONS_ENABLED, "false");
});
