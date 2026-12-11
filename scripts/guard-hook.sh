#!/bin/sh
# The Drex command gate's PreToolUse hook. Off unless the plugin's `gate` setting is true: Claude Code exports the
# setting as CLAUDE_PLUGIN_OPTION_GATE only once the user sets it, so unset means off, and this exits 0 before
# starting Python. When Python is missing or the gate crashes, it asks the person rather than letting the call through.
[ "${CLAUDE_PLUGIN_OPTION_GATE-false}" = true ] || exit 0

ask() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"Drex guard: the gate could not run (%s), so it asks you about this call."}}\n' "$1"
}

command -v python3 >/dev/null 2>&1 || { ask "python3 was not found"; exit 0; }
python3 "$(dirname "$0")/guardrails/hook.py" || ask "it exited with an error"
exit 0
