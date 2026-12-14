"""Build the tree the Claude plugin directory reads: the Claude Code plugin and nothing else.

The directory scans every file in the folder it is given and refuses a plugin whose folder also holds tests, evals,
build files or other agents' adapters. This repository keeps those next to the plugin, so the directory reads a
generated branch instead (`claude-directory`, written by .github/workflows/claude-directory.yml) that holds:

- .claude-plugin/plugin.json, and the listing icon at .claude-plugin/icon.png, where the directory looks for it;
- hooks/hooks.json, commands/ and skills/, as they are;
- the scripts the hooks and commands run, the helper the drex-for-harness skill runs, and the guardrails modules
  those import, found by following them rather than listed by hand;
- LICENSE and a short README that points back here.

Files come from `git ls-files`, so nothing untracked or ignored (caches, local notes) is ever copied.

    python3 tools/claude_directory.py build OUT_DIR
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ICON = "assets/icon.png"
# The drex-for-harness skill tells the agent to run this helper (`../../scripts/drex.py` from its SKILL.md).
SKILL_HELPER = "scripts/drex.py"
COPIED_AS_IS = ("LICENSE", "hooks/hooks.json")
COPIED_DIRS = ("commands", "skills")
PLUGIN_ROOT_PATH = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)")
# The hook scripts start Python from their own folder: python3 "$(dirname "$0")/guardrails/hook.py".
SCRIPT_DIR_PATH = re.compile(r"\$\(dirname \"\$0\"\)/([\w./-]+)")

README = """# Drex for Claude Code

This is the Claude plugin directory's copy of the Drex plugin. It is built from
[nace-ai/drex-agent-skills](https://github.com/nace-ai/drex-agent-skills), which has the setup steps, the reference,
and the source. Open issues and pull requests there.

To install it from that repository's own marketplace instead:

    /plugin install drex --marketplace nace-ai/drex-agent-skills
"""


def tracked(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True).stdout
    return [name for name in out.decode().split("\0") if name]


def local_imports(path: Path) -> set[Path]:
    """The sibling modules a script imports: `import check` or `from session import user_text` next to it."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            candidate = path.parent / (name.split(".")[0] + ".py")
            if candidate.is_file():
                found.add(candidate)
    return found


def scripts(root: Path) -> set[str]:
    """Every script the plugin can run, followed from the hooks, the commands and the skill's helper."""
    texts = [root / "hooks/hooks.json", *sorted((root / "commands").glob("*.md"))]
    pending = {SKILL_HELPER}
    for text in texts:
        pending |= set(PLUGIN_ROOT_PATH.findall(text.read_text(encoding="utf-8")))
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        path = root / name
        if not path.is_file():
            raise SystemExit(f"the plugin runs {name}, which does not exist")
        seen.add(name)
        if path.suffix == ".sh":
            pending |= {str((path.parent / rel).relative_to(root)) for rel in SCRIPT_DIR_PATH.findall(path.read_text())}
        elif path.suffix == ".py":
            pending |= {str(dep.relative_to(root)) for dep in local_imports(path)}
    return seen


def files(root: Path = ROOT) -> dict[str, str]:
    """The directory tree as {path in the tree: path in this repository}."""
    names = set(tracked(root))
    wanted = {name: name for name in COPIED_AS_IS}
    wanted |= {name: name for name in names if name.split("/", 1)[0] in COPIED_DIRS}
    wanted |= {name: name for name in scripts(root)}
    wanted[".claude-plugin/plugin.json"] = ".claude-plugin/plugin.json"
    wanted[".claude-plugin/icon.png"] = ICON
    missing = sorted(source for source in wanted.values() if source not in names)
    if missing:
        raise SystemExit(f"not tracked by git: {', '.join(missing)}")
    return dict(sorted(wanted.items()))


def build(out: Path, root: Path = ROOT) -> list[str]:
    """Write the tree into `out`, which must be empty or missing (a checkout's .git is left alone)."""
    out.mkdir(parents=True, exist_ok=True)
    if any(child.name != ".git" for child in out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    tree = files(root)
    for target, source in tree.items():
        (out / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / source, out / target)
    (out / "README.md").write_text(README, encoding="utf-8")
    return sorted([*tree, "README.md"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="write the tree").add_argument("out", type=Path)
    sub.add_parser("list", help="print the files the tree holds")
    args = parser.parse_args(argv)
    if args.command == "build":
        written = build(args.out)
        print(f"wrote {len(written)} files to {args.out}")
    else:
        print("\n".join(sorted([*files(), "README.md"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
