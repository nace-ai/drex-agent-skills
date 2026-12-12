#!/usr/bin/env node
// A thin wrapper: runs the plugin's scanner (python/skill_scan.py, Python 3.9+, standard library only) with the same
// arguments, and exits with its status (0 clean, 1 flagged, 2 not checked).
"use strict";
const { spawnSync } = require("node:child_process");
const { join } = require("node:path");

const script = join(__dirname, "..", "python", "skill_scan.py");
const NEW_ENOUGH = "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)";
for (const python of ["python3", "python"]) {
  // An older Python would fail on the scanner's syntax with status 1, which means "flagged": skip it.
  if (spawnSync(python, ["-I", "-c", NEW_ENOUGH], { stdio: "ignore" }).status !== 0) continue;
  const run = spawnSync(python, ["-I", script, ...process.argv.slice(2)], { stdio: "inherit" });
  if (run.error) {
    console.error(`drex-skill-scan: could not start ${python}: ${run.error.message}`);
    process.exit(2);
  }
  process.exit(run.status === null ? 2 : run.status);
}
console.error("drex-skill-scan: Python 3.9 or later is needed, and no python3 or python on PATH is");
process.exit(2);
