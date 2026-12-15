#!/bin/sh
# The Drex skill scan's PreSkillShellCommand hook. Off unless the plugin's `skill_scan` setting is true: Claude Code
# exports the setting as CLAUDE_PLUGIN_OPTION_SKILL_SCAN only once the user sets it, so unset means off, and this exits
# 0 before starting Python. When Python is missing or the scan crashes, it answers `ask`, which for this event keeps the
# skill's command from running (it never lets it through unchecked). Each answer below is a whole line.
[ "${CLAUDE_PLUGIN_OPTION_SKILL_SCAN-false}" = true ] || exit 0

if ! command -v python3 >/dev/null 2>&1; then
  echo '{"hookSpecificOutput":{"hookEventName":"PreSkillShellCommand","permissionDecision":"ask","permissionDecisionReason":"Drex skill scan: the check could not run (python3 was not found), so this command from the skill was not run."}}'
  exit 0
fi
python3 "$(dirname "$0")/guardrails/skill_hook.py" ||
  echo '{"hookSpecificOutput":{"hookEventName":"PreSkillShellCommand","permissionDecision":"ask","permissionDecisionReason":"Drex skill scan: the check could not run (it exited with an error), so this command from the skill was not run."}}'
exit 0
