#!/bin/sh
# The Drex command gate's PreToolUse hook. Off unless the plugin's `gate` setting is true: Claude Code exports the
# setting as CLAUDE_PLUGIN_OPTION_GATE only once the user sets it, so unset means off, and this exits 0 before
# starting Python. When Python is missing or the gate crashes, it asks the person rather than letting the call through.
# The gate never approves a call: hook.py prints `ask` or `deny`, or nothing, and each answer below is a whole line.
[ "${CLAUDE_PLUGIN_OPTION_GATE-false}" = true ] || exit 0

if ! command -v python3 >/dev/null 2>&1; then
  echo '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"Drex guard: the gate could not run (python3 was not found), so it asks you about this call."}}'
  exit 0
fi
python3 "$(dirname "$0")/guardrails/hook.py" ||
  echo '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"Drex guard: the gate could not run (it exited with an error), so it asks you about this call."}}'
exit 0
