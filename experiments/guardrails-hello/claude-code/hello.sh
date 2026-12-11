#!/bin/sh
# Gate off (the default, or never configured): exit before starting Python.
# Claude Code exports CLAUDE_PLUGIN_OPTION_GATE only once the user sets the option.
[ "${CLAUDE_PLUGIN_OPTION_GATE-}" = true ] || exit 0
exec python3 "${CLAUDE_PLUGIN_ROOT}/hello.py" claude-code
