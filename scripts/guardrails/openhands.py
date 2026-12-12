"""The Drex command gate's OpenHands adapter: OpenHands' PreToolUse and UserPromptSubmit hook. Python 3.9+, standard
library only. `openhands_install.py` writes it into `~/.openhands/hooks.json`.

It turns OpenHands' hook input into one call to the gate's entry point (`check.py`, in this process) and the answer
into OpenHands' hook output. Measured by running a real conversation on the OpenHands SDK 1.68.0, and on 1.21.0, the
one OpenHands CLI 1.16.0 runs (CON-576):

* `{"decision": "deny", "reason": ...}` on stdout (or exit 2) blocks the action, and the agent gets the reason as a
  rejection. Printing nothing allows it. There is no `ask`: `HookDecision.ASK` is commented out as "Future", and any
  other decision lets the action run. So an ask becomes a deny whose reason says how to let the call run
  (`check.py`).
* A hook that crashes, exits with another code, or times out lets the action run, so every failure here is a deny
  with the reason.
* Hooks run one at a time, for parallel calls too, before any of the calls runs.
* The input is `{event_type, tool_name, tool_input, session_id, working_dir, message, ...}`, where `tool_input` is the
  action's own fields (`tools.py`). There is no transcript, so the UserPromptSubmit event, which carries each message
  the user sends in `message`, is kept for the session (`session.record_request`) and read back here.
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
    import session as sessions
except Exception as error:  # noqa: BLE001 - a hook that crashes lets the call run, so this one denies instead
    check = None
    BROKEN = type(error).__name__


def gate_off() -> bool:
    return os.environ.get("DREX_GATE", "").strip().lower() in ("off", "0", "false", "no")


def emit_deny(reason: str) -> None:
    sys.stdout.write(json.dumps({"decision": "deny", "reason": reason}) + "\n")


def call_of(event: dict) -> dict:
    session_id = str(event.get("session_id") or os.environ.get("OPENHANDS_SESSION_ID") or "")
    return {
        "agent": "openhands",
        "tool": event.get("tool_name"),
        "arguments": event.get("tool_input"),
        "cwd": event.get("working_dir") or os.environ.get("OPENHANDS_PROJECT_DIR"),
        "session_id": session_id,
        "requests": sessions.stored_requests(session_id) if session_id else [],
        "can_ask": False,
    }


def main() -> int:
    started = time.monotonic()
    raw = sys.stdin.read()
    try:
        event = json.loads(raw)
    except ValueError:
        event = None
    kind = event.get("event_type") if isinstance(event, dict) else None
    if check is None:
        if kind in (None, "PreToolUse") and not gate_off():
            emit_deny(f"Drex guard: the gate could not start ({BROKEN}), so it stops the call. Tell the user: they can "
                      "reinstall it (sh openhands-gate.sh install) or start OpenHands with DREX_GATE=off to turn it off.")
        return 0
    if kind == "UserPromptSubmit":
        session_id = str(event.get("session_id") or os.environ.get("OPENHANDS_SESSION_ID") or "")
        if session_id and not gate_off():
            try:
                sessions.record_request(session_id, event.get("message"))
            except Exception:  # noqa: BLE001 - never hold up the user's message; the gate then sees fewer requests
                pass
        return 0
    if kind not in (None, "PreToolUse"):
        return 0
    payload = json.dumps(call_of(event)) if isinstance(event, dict) else raw
    result = check.finish(check.run(payload, started), "openhands")
    if result["decision"] != "allow":
        emit_deny(result["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
