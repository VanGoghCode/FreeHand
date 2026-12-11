#!/usr/bin/env node
// Bundle the Freehand CLI with PyInstaller into desktop/runtime/freehand. Build on each target OS/architecture (on
// Windows ARM64 with an ARM64 Python, for a native build). Never copy a developer's home, settings or credentials into
// the bundle. Node rather than sh, so that `npm run bundle:cli` also works where npm runs scripts with cmd.exe.
"use strict";
const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const root = path.join(__dirname, "..", "..");
const run = (cmd, args, env = process.env) => {
  const result = spawnSync(cmd, args, { cwd: root, stdio: "inherit", env, shell: false });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status || 1);
};

run("uv", ["run", "--with", "pyinstaller", "pyinstaller", "--noconfirm", "--clean", "--onedir", "--name", "freehand",
  "--distpath", "desktop/runtime", "--workpath", "desktop/.pyinstaller", "--specpath", "desktop/.pyinstaller",
  "--collect-all", "freehand", "--collect-all", "anthropic", "--collect-all", "prompt_toolkit",
  "--collect-all", "rich", "--hidden-import", "freehand.terminal_child", "--hidden-import", "freehand.conpty",
  "--hidden-import", "freehand.__main__", "desktop/bundle_entry.py"]);

const home = fs.mkdtempSync(path.join(os.tmpdir(), "freehand-bundle-"));
try {
  const exe = path.join(root, "desktop", "runtime", "freehand",
    process.platform === "win32" ? "freehand.exe" : "freehand");
  run(exe, ["--version"], { ...process.env, FREEHAND_HOME: home });
} finally {
  fs.rmSync(home, { recursive: true, force: true });
}
