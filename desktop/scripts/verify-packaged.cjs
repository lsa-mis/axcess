const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

if (!["darwin", "win32", "linux"].includes(process.platform)) {
  console.log(`Packaged runtime verification is not implemented for ${process.platform}.`);
  process.exit(0);
}

const desktopRoot = path.resolve(__dirname, "..");
const application =
  process.platform === "darwin"
    ? path.join(desktopRoot, "out", `Axcess-darwin-${process.arch}`, "Axcess.app")
    : path.join(desktopRoot, "out", `Axcess-${process.platform}-${process.arch}`);
const resources =
  process.platform === "darwin"
    ? path.join(application, "Contents", "Resources")
    : path.join(application, "resources");
const backendExecutable = process.platform === "win32" ? "axcess-server.exe" : "axcess-server";
const backend = path.join(resources, "backend-dist", "axcess-server", backendExecutable);
const electron = {
  darwin: path.join(application, "Contents", "MacOS", "Axcess"),
  win32: path.join(application, "Axcess.exe"),
  linux: path.join(application, "Axcess"),
}[process.platform];
const dataRoot = fs.mkdtempSync(path.join(os.tmpdir(), "axcess-package-check-"));
const verificationTimeoutMs = process.platform === "win32" ? 300_000 : 120_000;

try {
  const ocrRoot = path.join(resources, "ocr-runtime");
  const env = {
    ...process.env,
    AUDIT_DATA_DIR: dataRoot,
    AUDIT_DB_PATH: path.join(dataRoot, "audit.db"),
    AUDIT_BLOB_DIR: path.join(dataRoot, "blobs"),
    AUDIT_LOG_DIR: path.join(dataRoot, "logs"),
    AUDIT_ACCESS_TOKEN: "",
    AUDIT_NODE_EXECUTABLE: electron,
    AUDIT_NODE_RUN_AS_NODE: "1",
    AUDIT_RUNTIME_VERIFICATION_DIAGNOSTICS: "1",
    PLAYWRIGHT_BROWSERS_PATH: path.join(resources, "playwright-browsers"),
    TESSDATA_PREFIX: path.join(ocrRoot, "share", "tessdata"),
    PATH: [path.join(ocrRoot, "bin"), "/usr/bin", "/bin"].join(path.delimiter),
  };
  const result = spawnSync(backend, ["--verify-runtime"], {
    cwd: path.dirname(backend),
    env,
    encoding: "utf8",
    timeout: verificationTimeoutMs,
  });
  if (result.error) {
    const diagnostics = [result.stderr, result.stdout].filter(Boolean).join("\n").trim();
    throw new Error(
      `Packaged runtime verification could not complete: ${result.error.message}` +
        (diagnostics ? `\n${diagnostics}` : ""),
    );
  }
  if (result.status !== 0) {
    throw new Error(
      `Packaged runtime verification failed (${result.status}).\n${result.stderr || result.stdout}`,
    );
  }
  const lines = result.stdout.trim().split(/\r?\n/);
  const report = JSON.parse(lines.at(-1));
  for (const component of [
    "alfa",
    "axe_core",
    "chromium",
    "frontend",
    "python_backend",
    "reports",
    "url_scope",
  ]) {
    if (report[component] !== "available") {
      throw new Error(`Packaged ${component} verification did not pass.`);
    }
  }
  if (!String(report.ocr || "").startsWith("tesseract-")) {
    throw new Error("Packaged OCR verification did not report Tesseract.");
  }
  console.log(`Axcess packaged runtime verified: ${JSON.stringify(report)}`);
  verifyCommand();
} finally {
  fs.rmSync(dataRoot, { recursive: true, force: true });
}

// The `axcess` command inside the app (plan steps 10 and 12), as a person runs
// it with the app closed: in a home folder of its own, so it finds its reports
// through the app's real rule (command-environment.cjs, audit/installed_app.py)
// and starts its own server in the background.
function verifyCommand() {
  const command = path.join(
    resources,
    "backend-dist",
    "axcess-server",
    process.platform === "win32" ? "axcess.exe" : "axcess",
  );
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "axcess-command-check-"));
  const appData = {
    win32: path.join(home, "AppData", "Roaming"),
    darwin: path.join(home, "Library", "Application Support"),
    linux: path.join(home, ".config"),
  }[process.platform];
  const data = path.join(appData, "Axcess", "data");
  const env = { ...process.env, HOME: home, USERPROFILE: home, APPDATA: appData };
  for (const name of ["XDG_CONFIG_HOME", "AUDIT_DATA_DIR", "AUDIT_DB_PATH", "AUDIT_BLOB_DIR", "AUDIT_LOG_DIR"]) {
    delete env[name];
  }
  const run = (args, options = {}) => {
    const result = spawnSync(command, args, {
      cwd: home,
      env,
      encoding: "utf8",
      timeout: verificationTimeoutMs,
      ...options,
    });
    if (result.error) throw new Error(`The axcess command could not run: ${result.error.message}`);
    return result;
  };
  try {
    const help = run(["--help"]);
    if (help.status !== 0 || !help.stdout.includes("report")) {
      throw new Error(`axcess --help failed (${help.status}).\n${help.stderr || help.stdout}`);
    }
    const listed = run(["report", "list", "--json"]);
    if (listed.status !== 0) {
      const log = path.join(data, "logs", "background-server.log");
      const said = fs.existsSync(log) ? fs.readFileSync(log, "utf8").slice(-4000) : "(no log)";
      throw new Error(
        `axcess report list failed (${listed.status}).\n${listed.stderr}\n${listed.stdout}\n${said}`,
      );
    }
    JSON.parse(listed.stdout);
    if (!fs.existsSync(path.join(data, "server.json"))) {
      throw new Error(`The command's server did not use the app's data folder, ${data}.`);
    }
    const initialize = JSON.stringify({
      jsonrpc: "2.0",
      id: 1,
      method: "initialize",
      params: {
        protocolVersion: "2025-06-18",
        capabilities: {},
        clientInfo: { name: "verify-packaged", version: "1" },
      },
    });
    const mcp = run(["mcp"], { input: `${initialize}\n`, timeout: 60_000 });
    if (!mcp.stdout.includes('"serverInfo"')) {
      throw new Error(`axcess mcp did not answer.\n${mcp.stderr || mcp.stdout}`);
    }
    console.log("Axcess packaged command verified: help, a report list through a background server, MCP.");
  } finally {
    stopBackgroundServer(data);
    for (let attempt = 0; attempt < 20; attempt++) {
      try {
        fs.rmSync(home, { recursive: true, force: true });
        break;
      } catch {
        // Windows: the stopped server's files are let go a moment later.
        spawnSync(process.execPath, ["-e", "setTimeout(() => {}, 500)"]);
      }
    }
  }
}

function stopBackgroundServer(data) {
  let running = null;
  try {
    running = JSON.parse(fs.readFileSync(path.join(data, "server.json"), "utf8"));
  } catch {
    return;
  }
  try {
    process.kill(running.pid);
  } catch {
    // Already gone.
  }
}
