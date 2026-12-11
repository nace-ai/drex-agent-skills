"""The Drex command gate's Codex adapter: Codex's PreToolUse hook for `Bash` and `apply_patch`. Python 3.9+, standard
library only. `codex_install.py` writes it into `$CODEX_HOME/hooks.json`; Codex runs it only once the user trusts it.

It turns Codex's hook input into one call to the gate's entry point (`check.py`, in this process) and the answer into
Codex's hook output. Measured on Codex 0.174 (CON-550) and again on 0.176 (CON-555):

* Only `deny` (or exit 2) blocks. `ask` and `allow` count as a failed hook and the tool runs. So the gate allows by
  printing nothing, and an ask becomes a deny whose reason says how to let the call run (`check.py`).
* A hook that fails or times out lets the call run, so every failure here is a deny with the reason.
* The input has `session_id`, `transcript_path` (the rollout file, read for the user's own messages), `cwd`,
  `tool_name` (`Bash` or `apply_patch`) and `tool_input.command` (the command, or the patch text).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    import check
except Exception as error:  # noqa: BLE001 - a hook that crashes lets the call run, so this one denies instead
    check = None
    BROKEN = type(error).__name__


def emit_deny(reason: str) -> None:
    sys.stdout.write(json.dumps({
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}
    }) + "\n")


def call_of(event: dict) -> dict:
    return {
        "agent": "codex",
        "tool": event.get("tool_name"),
        "arguments": event.get("tool_input"),
        "cwd": event.get("cwd"),
        "session_id": event.get("session_id"),
        "transcript_path": event.get("transcript_path"),
        "can_ask": False,
    }


def main() -> int:
    started = time.monotonic()
    raw = sys.stdin.read()
    if check is None:
        if os.environ.get("DREX_GATE", "").strip().lower() in ("off", "0", "false", "no"):
            return 0
        emit_deny(f"Drex guard: the gate could not start ({BROKEN}), so it stops the call. Tell the user: they can "
                  "reinstall it (sh codex-gate.sh install) or start Codex with DREX_GATE=off to turn it off.")
        return 0
    try:
        event = json.loads(raw)
    except ValueError:
        event = None
    if isinstance(event, dict) and event.get("hook_event_name") not in (None, "PreToolUse"):
        return 0
    payload = json.dumps(call_of(event)) if isinstance(event, dict) else raw
    result = check.finish(check.run(payload, started), "codex")
    if result["decision"] != "allow":
        emit_deny(result["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
