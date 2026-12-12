#!/usr/bin/env node
// A thin wrapper: runs the plugin's scanner (python/skill_scan.py, Python 3.9+, standard library only) with the same
// arguments, and exits with its status (0 clean, 1 flagged, 2 not checked).
"use strict";
const { spawnSync } = require("node:child_process");
const { join } = require("node:path");

const script = join(__dirname, "..", "python", "skill_scan.py");
for (const python of ["python3", "python"]) {
  const run = spawnSync(python, ["-I", script, ...process.argv.slice(2)], { stdio: "inherit" });
  if (run.error && run.error.code === "ENOENT") continue;
  if (run.error) {
    console.error(`drex-skill-scan: could not start ${python}: ${run.error.message}`);
    process.exit(2);
  }
  process.exit(run.status === null ? 2 : run.status);
}
console.error("drex-skill-scan: Python 3.9 or later is needed (python3 was not found)");
process.exit(2);
