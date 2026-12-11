"""Hello-world gate for CON-550: shows each agent's allow, ask and deny, with no Drex call.

Reads one PreToolUse (or Stop) event as JSON on stdin. Usage: python3 hello.py claude-code|codex
Not the gate. CON-552 ports Intern's guard; this only proves the wiring.
"""
import json
import sys

AGENT = sys.argv[1] if len(sys.argv) > 1 else "claude-code"


def pre_tool_use(event):
    command = (event.get("tool_input") or {}).get("command", "")
    if "hello-deny" in command:
        decision = "deny"
    elif "hello-ask" in command:
        # Codex counts "ask" as a failed hook and runs the tool (CON-550), so its adapter denies instead.
        decision = "deny" if AGENT == "codex" else "ask"
    else:
        # Allow by printing nothing. An "allow" answer would skip Claude Code's own permission prompt.
        return
    reason = "hello-world gate: the command contains hello-%s" % ("deny" if "hello-deny" in command else "ask")
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}))


def user_said(transcript_path, word):
    """True when one of the user's own messages contains word (Claude Code transcript format)."""
    try:
        lines = open(transcript_path, encoding="utf-8")
    except (OSError, TypeError):
        return False
    with lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            message = row.get("message") or {}
            if row.get("type") != "user" or row.get("isMeta") or message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str) and word in content:
                return True
            if isinstance(content, list) and any(
                    part.get("type") == "text" and word in part.get("text", "") for part in content):
                return True
    return False


def stop(event):
    # Block the first stop only; stop_hook_active is true when Claude is already continuing for a Stop hook.
    if event.get("stop_hook_active") or not user_said(event.get("transcript_path"), "hello-stop"):
        return
    print(json.dumps({"decision": "block",
                      "reason": "hello-world done-gate: before stopping, run the command `echo hello-stop-continued`."}))


event = json.load(sys.stdin)
{"PreToolUse": pre_tool_use, "Stop": stop}.get(event.get("hook_event_name"), lambda _: None)(event)
