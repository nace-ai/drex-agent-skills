#!/usr/bin/env python3
"""Install the Drex command gate into Codex, check it, or take it out. Python 3.9+, standard library only.

    python3 scripts/guardrails/codex_install.py install     copy the gate into $CODEX_HOME and add its hook
    python3 scripts/guardrails/codex_install.py status      say whether the hook is installed and trusted
    python3 scripts/guardrails/codex_install.py uninstall   remove the hook and the copy

Codex plugins can no longer ship hooks (`plugin_hooks` is removed as of Codex 0.174): hooks come only from
`hooks.json` in `$CODEX_HOME` (default `~/.codex`) or in a project's `.codex/`. Codex runs a new or changed hook
only after the user trusts it, and until then skips it without a word. So `install` copies the gate's files to
`$CODEX_HOME/drex/guardrails/`, adds one PreToolUse group to `$CODEX_HOME/hooks.json` (keeping every other hook), and
tells the user to trust it. `status` asks Codex itself (`codex app-server`, `hooks/list`) whether the hook is trusted,
and says plainly when it is installed but not trusted.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
MATCHER = "^(Bash|apply_patch)$"
TIMEOUT_S = 15  # the gate keeps its own 10 s budget inside it
MARK = "drex/guardrails/codex.py"
FILES = ("check.py", "codex-gate.sh", "codex.py", "codex_install.py", "credential.py", "drex_api.py", "judge.py", "login.py",
         "rules.py", "session.py", "shell.py", "tools.py")
LIST_S = 20.0


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def gate_dir(home: Path) -> Path:
    return home / "drex" / "guardrails"


def python_command() -> str:
    """`python3` when the one on PATH is 3.9 or later, else this interpreter (which is)."""
    try:
        found = subprocess.run(["python3", "-c", "import sys; print(sys.version_info >= (3, 9))"],
                               capture_output=True, text=True, timeout=10)
        if found.stdout.strip() == "True":
            return "python3"
    except (OSError, subprocess.SubprocessError):
        pass
    return sys.executable


def hook_command(home: Path) -> str:
    return f"{shlex.quote(python_command())} {shlex.quote(str(gate_dir(home) / 'codex.py'))}"


def read_hooks(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"hooks": {}}
    except ValueError:
        raise SystemExit(f"{path} is not valid JSON; fix it first, then run install again.") from None
    if not isinstance(data, dict) or not isinstance(data.setdefault("hooks", {}), dict):
        raise SystemExit(f"{path} does not hold a hooks object; fix it first, then run install again.")
    if not isinstance(data["hooks"].get("PreToolUse", []), list):
        raise SystemExit(f"{path} has a PreToolUse that is not a list; fix it first, then run install again.")
    return data


def is_ours(group: object) -> bool:
    return isinstance(group, dict) and any(
        isinstance(h, dict) and MARK in str(h.get("command", "")) for h in group.get("hooks") or []
    )


def without_ours(data: dict) -> dict:
    groups = data["hooks"].get("PreToolUse")
    if isinstance(groups, list):
        kept = [g for g in groups if not is_ours(g)]
        if kept:
            data["hooks"]["PreToolUse"] = kept
        else:
            del data["hooks"]["PreToolUse"]
    return data


def write_hooks(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(str(temporary), str(path))


def install(home: Path) -> str:
    if sys.version_info < (3, 9):
        raise SystemExit("The Drex command gate needs Python 3.9 or later.")
    target = gate_dir(home)
    target.mkdir(parents=True, exist_ok=True)
    if HERE != target.resolve():  # run again from the copy, it keeps the files it has
        for name in FILES:
            shutil.copy2(str(HERE / name), str(target / name))
    path = home / "hooks.json"
    data = without_ours(read_hooks(path))
    group = {"matcher": MATCHER, "hooks": [
        {"type": "command", "command": hook_command(home), "timeout": TIMEOUT_S, "statusMessage": "Drex guard"}
    ]}
    data["hooks"].setdefault("PreToolUse", []).append(group)
    write_hooks(path, data)
    return (f"Installed the Drex command gate in {path} (its files are in {target}).\n"
            "Codex runs a new hook only after you trust it, and skips it silently until then. To trust it, start "
            "`codex` in a terminal: it shows \"Hooks need review\"; review the Drex guard hook and trust it. "
            "`codex exec` cannot trust hooks.\n\n" + status(home))


def uninstall(home: Path) -> str:
    path = home / "hooks.json"
    if path.exists():
        write_hooks(path, without_ours(read_hooks(path)))
    shutil.rmtree(str(gate_dir(home)), ignore_errors=True)
    with contextlib.suppress(OSError):
        gate_dir(home).parent.rmdir()  # $CODEX_HOME/drex, when nothing else is in it
    return f"Removed the Drex command gate from {path}."


def listed_hooks(home: Path, cwd: str) -> Optional[list]:
    """The hooks Codex sees from `cwd`, with their trust, from `codex app-server`'s `hooks/list`; None when Codex
    could not be asked."""
    env = dict(os.environ, CODEX_HOME=str(home))
    try:
        process = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, env=env)
    except OSError:
        return None
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "drex-guard", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "hooks/list", "params": {"cwds": [cwd]}},
    ]
    # app-server stops at the end of its input, so the input stays open until the answer to hooks/list is read. A
    # thread reads its lines, so the wait has a deadline without mixing select() with buffered reads.
    lines: "queue.Queue[Optional[str]]" = queue.Queue()

    def read() -> None:
        with contextlib.suppress(OSError, ValueError):
            for line in process.stdout:
                lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    deadline = time.monotonic() + LIST_S
    try:
        process.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        process.stdin.flush()
        while True:
            line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
            if line is None:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == 2:
                return _hooks_of(message.get("result"))
    except (OSError, queue.Empty):
        return None
    finally:
        process.kill()
        process.wait()
        for pipe in (process.stdin, process.stdout):
            with contextlib.suppress(OSError):
                pipe.close()


def _hooks_of(result: object) -> Optional[list]:
    """The hooks in a `hooks/list` result (`{data: [{hooks: [...]}, ...]}`); None when it has another shape."""
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list):
        return None
    entries = [entry.get("hooks") for entry in data if isinstance(entry, dict)]
    return [hook for hooks in entries if isinstance(hooks, list) for hook in hooks if isinstance(hook, dict)]


def status(home: Path, cwd: Optional[str] = None) -> str:
    path = home / "hooks.json"
    try:
        installed = any(is_ours(g) for g in read_hooks(path)["hooks"].get("PreToolUse") or [])
    except SystemExit as error:
        return str(error)
    if not installed or not (gate_dir(home) / "codex.py").exists():
        return "The Drex command gate is not installed in Codex. Run: sh scripts/guardrails/codex-gate.sh install"
    lines = []
    hooks = listed_hooks(home, cwd or os.getcwd())
    ours = [h for h in hooks or [] if MARK in str(h.get("command", ""))]
    if hooks is None:
        lines.append("Installed. Codex could not be asked whether you trust the hook (is `codex` on PATH?).")
    elif not ours:
        lines.append("Installed, but Codex does not list the hook. Check hooks.json and that hooks are enabled "
                     "(`codex features list` shows `hooks`).")
    elif all(h.get("trustStatus") == "trusted" and h.get("enabled", True) for h in ours):
        lines.append("Installed and trusted: Codex runs the gate before each Bash and apply_patch call.")
    else:
        found = ", ".join(sorted({str(h.get("trustStatus")) for h in ours}))
        lines.append(f"INSTALLED BUT NOT TRUSTED ({found}): Codex skips the gate silently, so nothing is checked. "
                     "Start `codex` in a terminal and trust the Drex guard hook under \"Hooks need review\".")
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
    home = codex_home()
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
