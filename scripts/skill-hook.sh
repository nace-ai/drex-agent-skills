#!/bin/sh
# The Drex skill scan's PreSkillShellCommand hook. Off unless the plugin's `skill_scan` setting is true: Claude Code
# exports the setting as CLAUDE_PLUGIN_OPTION_SKILL_SCAN only once the user sets it, so unset means off, and this exits
# 0 before starting Python. When Python is missing or the scan crashes, it answers `ask`, which for this event keeps the
# skill's command from running (it never lets it through unchecked).
[ "${CLAUDE_PLUGIN_OPTION_SKILL_SCAN-false}" = true ] || exit 0

ask() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreSkillShellCommand","permissionDecision":"ask","permissionDecisionReason":"Drex skill scan: the check could not run (%s), so this command from the skill was not run."}}\n' "$1"
}

command -v python3 >/dev/null 2>&1 || { ask "python3 was not found"; exit 0; }
python3 "$(dirname "$0")/guardrails/skill_hook.py" || ask "it exited with an error"
exit 0
