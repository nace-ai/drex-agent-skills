#!/usr/bin/env python3
"""Install the Drex command gate into OpenHands, check it, or take it out. Python 3.9+, standard library only.

    python3 scripts/guardrails/openhands_install.py install     copy the gate into ~/.openhands and add its hooks
    python3 scripts/guardrails/openhands_install.py status      say whether the hooks are installed and in force here
    python3 scripts/guardrails/openhands_install.py uninstall   remove the hooks and the copy

The OpenHands CLI (1.16.0) loads hooks from one `hooks.json`: the project's `.openhands/hooks.json` when it exists,
else the user's `~/.openhands/hooks.json` (`OH_PERSISTENCE_DIR` replaces `~/.openhands` on newer SDKs). It reads the
first it finds and never merges them, so a project with its own `hooks.json` runs without the gate; `status` says so.
OpenHands has no step where the user trusts a hook. An SDK application passes its own `hook_config` instead; it can
load this file with `HookConfig.load(path=...)` (README).

`install` copies the gate's files to `~/.openhands/drex/guardrails/` and adds two groups to `~/.openhands/hooks.json`,
keeping every other hook: PreToolUse for the tools the gate judges, and UserPromptSubmit, which hands the gate each
message the user sends (OpenHands' hooks get no transcript).
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import sys
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from codex_install import python_command, read_hooks, write_hooks  # noqa: E402

MATCHER = ("^(terminal|file_editor|planning_file_editor|apply_patch|grep|glob|read_file|write_file|edit|"
           "list_directory)$")
TIMEOUT_S = 15  # the gate keeps its own 10 s budget inside it; OpenHands lets the call run when a hook times out
MARK = "drex/guardrails/openhands.py"
EVENTS = ("PreToolUse", "UserPromptSubmit")
FILES = ("check.py", "codex_install.py", "credential.py", "drex_api.py", "judge.py", "login.py", "openhands-gate.sh",
         "openhands.py", "openhands_install.py", "rules.py", "session.py", "shell.py", "tools.py")


def openhands_home() -> Path:
    return Path(os.environ.get("OH_PERSISTENCE_DIR") or Path.home() / ".openhands")


def gate_dir(home: Path) -> Path:
    return home / "drex" / "guardrails"


def hook_command(home: Path) -> str:
    return f"{shlex.quote(python_command())} {shlex.quote(str(gate_dir(home) / 'openhands.py'))}"


def is_ours(group: object) -> bool:
    return isinstance(group, dict) and any(
        isinstance(h, dict) and MARK in str(h.get("command", "")) for h in group.get("hooks") or []
    )


def without_ours(data: dict) -> dict:
    for event in EVENTS:
        groups = data["hooks"].get(event)
        if isinstance(groups, list):
            kept = [g for g in groups if not is_ours(g)]
            if kept:
                data["hooks"][event] = kept
            else:
                del data["hooks"][event]
    return data


def read(path: Path) -> dict:
    data = read_hooks(path)
    if not isinstance(data["hooks"].get("UserPromptSubmit", []), list):
        raise SystemExit(f"{path} has a UserPromptSubmit that is not a list; fix it first, then run install again.")
    return data


def install(home: Path) -> str:
    if sys.version_info < (3, 9):
        raise SystemExit("The Drex command gate needs Python 3.9 or later.")
    target = gate_dir(home)
    target.mkdir(parents=True, exist_ok=True)
    if HERE != target.resolve():  # run again from the copy, it keeps the files it has
        for name in FILES:
            shutil.copy2(str(HERE / name), str(target / name))
    path = home / "hooks.json"
    data = without_ours(read(path))
    hook = {"type": "command", "command": hook_command(home), "timeout": TIMEOUT_S}
    data["hooks"].setdefault("PreToolUse", []).append({"matcher": MATCHER, "hooks": [dict(hook)]})
    data["hooks"].setdefault("UserPromptSubmit", []).append({"matcher": "*", "hooks": [dict(hook)]})
    write_hooks(path, data)
    return f"Installed the Drex command gate in {path} (its files are in {target}).\n\n" + status(home)


def uninstall(home: Path) -> str:
    path = home / "hooks.json"
    if path.exists():
        write_hooks(path, without_ours(read(path)))
    shutil.rmtree(str(gate_dir(home)), ignore_errors=True)
    with contextlib.suppress(OSError):
        gate_dir(home).parent.rmdir()  # ~/.openhands/drex, when nothing else is in it
    return f"Removed the Drex command gate from {path}."


def installed(path: Path) -> bool:
    try:
        hooks = read(path)["hooks"]
    except SystemExit:
        return False
    return all(any(is_ours(g) for g in hooks.get(event) or []) for event in EVENTS)


def status(home: Path, cwd: Optional[str] = None) -> str:
    path = home / "hooks.json"
    try:
        read(path)
    except SystemExit as error:
        return str(error)
    if not installed(path) or not (gate_dir(home) / "openhands.py").exists():
        return "The Drex command gate is not installed in OpenHands. Run: sh scripts/guardrails/openhands-gate.sh install"
    lines = ["Installed: OpenHands runs the gate before each terminal, file edit, patch, read and search call."]
    project = Path(cwd or os.getcwd()) / ".openhands" / "hooks.json"
    if project.exists() and project.resolve() != path.resolve() and not installed(project):
        lines.append(f"NOT IN FORCE HERE: {project} exists, and OpenHands then reads only that file, so it runs "
                     f"without the gate in this project. Add the two Drex groups from {path} to it.")
    if os.environ.get("DREX_GATE", "").strip().lower() in ("off", "0", "false", "no"):
        lines.append("DREX_GATE is off in this environment, so the gate lets every call run.")
    sys.path.insert(0, str(gate_dir(home)))
    try:
        import login
        lines.append(login.status(login.Store()))
    except Exception:  # noqa: BLE001 - the sign-in line is a courtesy
        pass
    return "\n".join(lines)


def main(argv: Optional[list] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    action = argv[0] if argv else "status"
    home = openhands_home()
    if action == "install":
        print(install(home))
    elif action == "status":
        print(status(home))
    elif action == "uninstall":
        print(uninstall(home))
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
