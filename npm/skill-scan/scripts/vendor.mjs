// Copies the scanner's Python files from the plugin (scripts/guardrails) into python/, so the package runs the same
// code as the plugin's hook and /drex:skill-scan.
import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, "..", "..", "..", "scripts", "guardrails");
const target = join(here, "..", "python");
mkdirSync(target, { recursive: true });
for (const name of ["skill_scan.py", "drex_api.py", "credential.py"]) {
  copyFileSync(join(source, name), join(target, name));
}
