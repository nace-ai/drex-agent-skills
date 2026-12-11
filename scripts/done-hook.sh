#!/bin/sh
# The Drex done-gate's Stop hook. Off unless the plugin's `done_gate` setting is true: Claude Code exports the setting
# as CLAUDE_PLUGIN_OPTION_DONE_GATE only once the user sets it, so unset means off, and this exits 0 before starting
# Python. It only ever makes the agent continue: when Python is missing or the gate fails, the agent stops as it would.
[ "${CLAUDE_PLUGIN_OPTION_DONE_GATE-false}" = true ] || exit 0
command -v python3 >/dev/null 2>&1 || exit 0
python3 "$(dirname "$0")/guardrails/done_hook.py" || true
exit 0
