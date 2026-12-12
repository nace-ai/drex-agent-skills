"""The Drex skill scan's Claude Code hook: `PreSkillShellCommand`, which runs before each shell command a skill or
command runs as it loads (its `` !`command` `` lines). Python 3.9+, standard library only. `scripts/skill-hook.sh`
starts it only when the plugin's `skill_scan` setting is on.

One Drex request asks the scanner's three questions (`skill_scan.py`) about the command, with the start of the
skill's text when it can be found. A question at or above its threshold denies the command, naming what was found.
Otherwise the hook prints nothing and the command runs (a hook's `allow` adds nothing for this event).

When Drex does not answer (an error, no credential, the deadline), the hook answers `ask` with the reason, as the
command gate does. For this event Claude Code does not prompt: `ask` keeps the command from running, like `deny`
(Claude Code 2.1.332's hook schema; CON-566). The hook keeps its own deadline, shorter than its timeout in
hooks.json, because a hook that times out lets the command run.

Sent to Drex, and nothing else: the command, the skill's name, and the first characters of its SKILL.md.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import skill_scan  # noqa: E402

FAILED = "Drex skill scan: the check failed ({}), so this command from the skill was not run."
_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def emit(decision: str, reason: str) -> None:
    sys.stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreSkillShellCommand",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}) + "\n")


def _version(path: Path) -> tuple:
    """A cache directory's version, for newest-first order: "0.14.0" after "0.9.1"."""
    return tuple(int(part) if part.isdigit() else -1 for part in re.split(r"[.+-]", path.name))


def _plugin_roots(plugin: str, home: Path) -> List[Path]:
    """Where the plugin `plugin` is installed: drex itself, the install paths Claude Code records, then its cached
    versions, newest first."""
    roots: List[Path] = []
    own = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if own:
        try:
            if json.loads((Path(own) / ".claude-plugin" / "plugin.json").read_text()).get("name") == plugin:
                roots.append(Path(own))
        except (OSError, ValueError, AttributeError):
            pass
    try:
        installed = json.loads((home / "plugins" / "installed_plugins.json").read_text()).get("plugins") or {}
        for key, entries in installed.items():
            if key.split("@")[0] == plugin and isinstance(entries, list):
                roots += [Path(e["installPath"]) for e in entries if isinstance(e, dict) and e.get("installPath")]
    except (OSError, ValueError, AttributeError):
        pass
    roots += sorted((home / "plugins").glob(f"cache/*/{plugin}/*"), key=_version, reverse=True)[:8]
    return roots


def candidates(name: str, cwd: str) -> List[Tuple[Path, Path]]:
    """Where the skill or command `name` (`skill`, or `plugin:skill` for a plugin's) may be defined, in the order
    Claude Code prefers them (personal before project, a skill before a command), each with the directory its file
    must stay inside."""
    plugin, _, own = name.rpartition(":")
    if not own or not _NAME.match(own) or own.startswith(".") or (plugin and (not _NAME.match(plugin) or plugin.startswith("."))):
        return []
    home = Path.home() / ".claude"
    if plugin:
        bases = _plugin_roots(plugin, home)
    else:
        project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd or ".")
        bases = [home, project / ".claude"]
    found: List[Tuple[Path, Path]] = []
    for base in bases:
        found += [(base / "skills" / own / "SKILL.md", base / "skills" / own),
                  (base / "commands" / f"{own}.md", base / "commands")]
    return found


def skill_text(name: str, cwd: str) -> Optional[str]:
    for path, within in candidates(name, cwd):
        text = skill_scan.read_text(path, skill_scan.COMMAND_SKILL_CHARS, within=within)
        if text:
            return text
    return None


def check(event: dict, started: float) -> None:
    if event.get("hook_event_name") != "PreSkillShellCommand":
        return
    tool_input = event.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command.strip():
        return
    name = str(event.get("command_name") or "")
    state = skill_scan.command_state(command, name or "(not named)", skill_text(name, str(event.get("cwd") or "")))
    deadline = min(started + skill_scan.BUDGET_S, time.monotonic() + skill_scan.DREX_S)
    (answers, error), = skill_scan.ask([state], deadline)
    if answers is None:
        emit("ask", f"Drex skill scan: Drex could not check this command ({error}), so it was not run.")
        return
    found = skill_scan.flags(answers)
    if found:
        what = "; ".join(f"{skill_scan.WHAT[q]} (P={p:.2f})" for q, p in found)
        emit("deny", f"Drex skill scan: this command from {name or 'a skill'} {what}. It was not run. "
                     "If you trust the skill, turn the plugin's skill_scan setting off.")


def main() -> int:
    started = time.monotonic()
    if sys.version_info < (3, 9):
        emit("ask", FAILED.format("it needs Python 3.9 or later"))
        return 0
    try:
        event = json.load(sys.stdin)
    except ValueError:
        emit("ask", FAILED.format("it could not read the hook's input"))
        return 0
    try:
        check(event if isinstance(event, dict) else {}, started)
    except Exception as error:  # noqa: BLE001 - a crash keeps the command from running; the message may hold content
        emit("ask", FAILED.format(type(error).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
