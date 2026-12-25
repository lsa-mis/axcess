const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {
  appCommand,
  appDataDir,
  contentSecurityPolicy,
  desktopEnvironment,
  desktopPaths,
  serverEnvironment,
  historyStepFor,
  isAxcessUrl,
  isSafeExternalUrl,
  nextZoomLevel,
  portableDataDir,
  requestedScreen,
  windowAddress,
  windowsUpdateMethod,
  zoomActionFor,
  MAX_ZOOM_LEVEL,
  MIN_ZOOM_LEVEL,
  ZOOM_STEP,
} = require("../src/runtime.cjs");

/** Read one directive's source list out of the policy string. */
function directive(name) {
  const found = contentSecurityPolicy()
    .split(";")
    .map((part) => part.trim())
    .find((part) => part === name || part.startsWith(`${name} `));
  assert.ok(found, `policy is missing the ${name} directive`);
  return found.slice(name.length).trim().split(/\s+/).filter(Boolean);
}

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

test("the page inspector's capture can resolve and style itself", () => {
  // A `srcdoc` frame inherits this policy, so the capture's <base href> and the
  // scanned site's stylesheets, fonts and images must all be permitted here.
  // `base-uri 'none'` silently dropped the <base>, which left every inspected
  // page unstyled and its highlighted element collapsed out of view.
  for (const source of ["http:", "https:"]) {
    assert.ok(
      directive("base-uri").includes(source),
      `base-uri must admit ${source} so the capture's <base href> survives`,
    );
    for (const name of ["style-src", "img-src", "font-src"]) {
      assert.ok(
        directive(name).includes(source),
        `${name} must admit ${source} so the capture loads the live site's assets`,
      );
    }
  }
  assert.ok(
    !directive("base-uri").includes("'none'"),
    "base-uri 'none' drops the inspector's <base href>",
  );
  // The inspector outlines the flagged element with inline styles.
  assert.ok(directive("style-src").includes("'unsafe-inline'"));
});

test("relaxing the inspector's styling does not loosen script execution", () => {
  // The capture is untrusted scanned markup. It may style itself; it may never
  // execute, embed, call out or submit.
  assert.deepEqual(directive("script-src"), ["'self'"]);
  assert.deepEqual(directive("object-src"), ["'none'"]);
  // Axcess frames only its own pages (Compare reports), never a scanned site.
  assert.deepEqual(directive("frame-src"), ["'self'"]);
  assert.deepEqual(directive("connect-src"), ["'self'"]);
  assert.deepEqual(directive("form-action"), ["'self'"]);
  // Only Axcess may frame Axcess: other sites still cannot (clickjacking).
  assert.deepEqual(directive("frame-ancestors"), ["'self'"]);
  assert.deepEqual(directive("default-src"), ["'self'"]);
  assert.ok(!contentSecurityPolicy().includes("unsafe-eval"));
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

test("the output tail keeps only the end of a line that is too long", () => {
  const tail = new OutputTail(2, 10);
  tail.push("a line of its own\n");
  assert.equal(tail.text(), "…f its own");
  // One line that never ends, in many pieces.
  for (let piece = 0; piece < 1_000; piece += 1) tail.push("0123456789");
  tail.push("the reason");
  assert.equal(tail.text(), "…f its own\n…he reason");
  // The app's own limits: what the failure page can be given.
  const full = new OutputTail();
  full.push(`${"x".repeat(9_000)}\n`.repeat(60) + "y".repeat(9_000));
  assert.equal(full.text().length, 41 * 2_000 + 40);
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

test("appData is where Electron puts it on each system", () => {
  const home = "/home/a";
  assert.equal(appDataDir({ platform: "linux", env: {}, home }), path.join(home, ".config"));
  assert.equal(appDataDir({ platform: "linux", env: { XDG_CONFIG_HOME: "/cfg" }, home }), "/cfg");
  // A relative XDG_CONFIG_HOME is not one, by the XDG rule Electron follows.
  assert.equal(
    appDataDir({ platform: "linux", env: { XDG_CONFIG_HOME: "cfg" }, home }),
    path.join(home, ".config"),
  );
  assert.equal(
    appDataDir({ platform: "darwin", env: {}, home }),
    path.join(home, "Library", "Application Support"),
  );
  assert.equal(appDataDir({ platform: "win32", env: { APPDATA: "C:/Users/a/AppData/Roaming" }, home }), "C:/Users/a/AppData/Roaming");
});

test("the window, its server and the command share one data folder", () => {
  const given = {
    platform: "win32",
    env: { APPDATA: "/Roaming" },
    home: "/Users/a",
    execPath: path.join("/portable", "Axcess", "Axcess.exe"),
    exists: () => false,
  };
  assert.deepEqual(desktopPaths({ ...given, packaged: true }), {
    userData: path.join("/Roaming", "Axcess"),
    portable: null,
  });
  const portable = path.join("/portable", "Axcess", "Axcess data");
  const withFolder = { ...given, exists: (candidate) => candidate === portable };
  assert.equal(desktopPaths({ ...withFolder, packaged: true }).userData, portable);
  // A copy run from source is never portable.
  assert.equal(desktopPaths({ ...withFolder, packaged: false }).portable, null);
});

test("a server the command starts gets the window's own environment", () => {
  const portable = path.join("/portable", "Axcess", "Axcess data");
  const made = serverEnvironment({
    platform: "win32",
    env: { APPDATA: "/Roaming", PATH: "/bin" },
    home: "/Users/a",
    execPath: path.join("/portable", "Axcess", "Axcess.exe"),
    resourcesPath: path.join("/portable", "Axcess", "resources"),
    packaged: true,
    exists: (candidate) => candidate === portable,
  });
  assert.equal(made.environment.AUDIT_DATA_DIR, path.join(portable, "data"));
  assert.equal(made.environment.AUDIT_NODE_EXECUTABLE, path.join("/portable", "Axcess", "Axcess.exe"));
  assert.deepEqual(JSON.parse(made.environment.AUDIT_APP_COMMAND), [
    path.join("/portable", "Axcess", "Axcess.exe"),
  ]);
  // A portable copy's temporary files stay in its folder, for its server too.
  assert.equal(made.environment.TEMP, path.join(portable, "temporary files"));
  const appImage = serverEnvironment({
    platform: "linux",
    env: {},
    home: "/home/a",
    execPath: "/tmp/.mount_x/Axcess",
    resourcesPath: "/tmp/.mount_x/resources",
    packaged: true,
    appImage: "/home/a/Axcess.AppImage",
    exists: () => false,
  });
  assert.equal(appImage.environment.AUDIT_DATA_DIR, path.join("/home/a", ".config", "Axcess", "data"));
  assert.deepEqual(JSON.parse(appImage.environment.AUDIT_APP_COMMAND), ["/home/a/Axcess.AppImage"]);
  assert.equal(appImage.environment.TEMP, undefined);
});

test("only a copy Setup installed updates in place", () => {
  const exe = path.join("/Programs", "Axcess", "Axcess.exe");
  const uninstaller = path.join("/Programs", "Axcess", "Uninstall Axcess.exe");
  assert.equal(windowsUpdateMethod({ execPath: exe, exists: (p) => p === uninstaller }), "installer");
  assert.equal(windowsUpdateMethod({ execPath: exe, exists: () => false }), "download");
});


test("--open= names the screen to show", () => {
  assert.equal(requestedScreen(["Axcess", "--open=/scans/12?a=b=c"]), "/scans/12?a=b=c");
  assert.equal(requestedScreen(["Axcess", "--open=/a", "--open=/b"]), "/b");
  assert.equal(requestedScreen(["Axcess", "--open="]), null);
  assert.equal(requestedScreen(["Axcess", "--open", "/scans/12"]), null);
  assert.equal(requestedScreen(["Axcess"]), null);
});

test("the app says how to call it again", () => {
  const given = { execPath: "/x/axcess", appPath: "/repo/desktop", appImage: undefined };
  assert.deepEqual(appCommand({ ...given, packaged: false }), ["/x/axcess", "/repo/desktop"]);
  assert.deepEqual(appCommand({ ...given, packaged: true }), ["/x/axcess"]);
  // Its contents are mounted only while it runs, so the file itself.
  assert.deepEqual(appCommand({ ...given, packaged: true, appImage: "/home/a/Axcess.AppImage" }), [
    "/home/a/Axcess.AppImage",
  ]);
  const env = desktopEnvironment({
    userDataPath: "u",
    electronExecutable: "e",
    resourcesPath: "r",
    packaged: false,
    command: ["/x/axcess", "/repo/desktop"],
    inherited: {},
  });
  assert.deepEqual(JSON.parse(env.AUDIT_APP_COMMAND), ["/x/axcess", "/repo/desktop"]);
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

const ORIGIN = "http://127.0.0.1:43125";
const serverFile = (address = ORIGIN) => () => JSON.stringify({ address, pid: 1, key: "k3y" });
const answer = (body, ok = true, status = 200) => async () => ({ ok, status, json: async () => body });

test("the window opens through a one-time link, not with the key", async () => {
  const asked = [];
  const address = await windowAddress({
    origin: ORIGIN,
    dataRoot: "/data",
    next: "/scans/12",
    readFile: (file) => {
      assert.equal(file, path.join("/data", "server.json"));
      return serverFile()();
    },
    request: async (url, options) => {
      asked.push([url, options.headers["X-Access-Token"], options.body]);
      return answer({ path: "/open?code=abc&next=%2Fapp%2F" })();
    },
  });
  assert.deepEqual(asked, [[`${ORIGIN}/api/open-links`, "k3y", '{"next":"/scans/12"}']]);
  assert.equal(address, `${ORIGIN}/open?code=abc&next=%2Fapp%2F`);
});

test("the window does not open with another backend's key or address", async () => {
  const options = { origin: ORIGIN, dataRoot: "/data" };
  const never = () => assert.fail("the key must not be sent");
  await assert.rejects(
    windowAddress({ ...options, readFile: serverFile("http://127.0.0.1:1"), request: never }),
    /another address/,
  );
  await assert.rejects(
    windowAddress({ ...options, readFile: serverFile(), request: answer({}, false, 401) }),
    /error 401/,
  );
  await assert.rejects(
    windowAddress({
      ...options,
      readFile: serverFile(),
      request: answer({ path: "https://evil.example/" }),
    }),
    /not its own/,
  );
});
