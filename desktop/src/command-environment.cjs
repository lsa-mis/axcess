// What the installed app would give its server, for programs that are not the
// app window: the `axcess` command and the server it starts while the app is
// closed (`axcess-server --background`). They run this file with the app's own
// program as plain Node:
//
//   ELECTRON_RUN_AS_NODE=1 <app program> <resources>/app.asar/src/command-environment.cjs
//
// and read one line of JSON: { userData, portable, environment }. So the
// data folder and the server's environment are decided in one place,
// serverEnvironment in runtime.cjs, which the window uses too (plan step 12).
// Plain Node needs no display, so this works over SSH. See
// src/audit/installed_app.py.
const fs = require("node:fs");
const os = require("node:os");

const { serverEnvironment } = require("./runtime.cjs");

const result = serverEnvironment({
  platform: process.platform,
  env: process.env,
  home: os.homedir(),
  execPath: process.execPath,
  resourcesPath: process.resourcesPath,
  packaged: true,
  appImage: process.env.APPIMAGE,
  exists: fs.existsSync,
});
process.stdout.write(`${JSON.stringify(result)}\n`);
