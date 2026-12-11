"""The Drex command gate's Claude Code adapter: the PreToolUse hook for `Bash`, `Write`, `Edit`, `Read`,
`Grep` and `Glob`. Python 3.9+, standard library only. `scripts/guard-hook.sh` starts it only when the plugin's `gate` setting is on.

It turns Claude Code's hook input into one call to the gate's entry point (`check.py`, in this process) and its answer
into Claude Code's hook output. Claude Code can ask the person, so an `ask` stays an `ask`: a permission prompt, which a
`-p` run denies.

The hook allows by printing nothing, never `allow`: a hook's `allow` would skip Claude Code's own permission prompt
(CON-550). The gate keeps its own deadline, shorter than the hook's timeout, because a hook that times out lets the
call run.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check  # noqa: E402

ASK_ON_FAILURE = check.FAILED


def emit(decision: Optional[str], reason: str = "", message: Optional[str] = None) -> None:
    """Print the hook's answer: `ask` or `deny` with a reason, and an optional message for the person. Nothing at
    all allows the call."""
    out: dict = {}
    if decision is not None:
        out["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    if message:
        out["systemMessage"] = message
    if out:
        sys.stdout.write(json.dumps(out) + "\n")


def call_of(event: dict) -> Optional[dict]:
    """The gate's input for a Claude Code PreToolUse event; None for any other event."""
    if event.get("hook_event_name") != "PreToolUse":
        return None
    cwd = event.get("cwd") or os.getcwd()
    return {
        "agent": "claude-code",
        "tool": event.get("tool_name"),
        "arguments": event.get("tool_input"),
        "cwd": cwd,
        "project_dir": os.environ.get("CLAUDE_PROJECT_DIR") or cwd,
        "session_id": event.get("session_id"),
        "transcript_path": event.get("transcript_path"),
        "can_ask": True,
    }


def gate(event: dict, started: float) -> None:
    call = call_of(event)
    if call is None:
        return
    result = check.decide(call, started)
    emit(None if result["decision"] == "allow" else result["decision"], result["reason"], result["message"])


def main() -> int:
    started = time.monotonic()
    if sys.version_info < (3, 9):
        emit("ask", ASK_ON_FAILURE.format("it needs Python 3.9 or later"))
        return 0
    try:
        event = json.load(sys.stdin)
    except ValueError:
        emit("ask", ASK_ON_FAILURE.format("it could not read the hook's input"))
        return 0
    try:
        gate(event if isinstance(event, dict) else {}, started)
    except Exception as error:  # noqa: BLE001 - a crash asks, never allows silently; the message may hold user content
        emit("ask", ASK_ON_FAILURE.format(type(error).__name__))
    check.sweep()
    return 0


if __name__ == "__main__":
    sys.exit(main())
