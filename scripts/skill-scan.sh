#!/bin/sh
# /drex:skill-scan: check a skill or an MCP server's tools with Drex before installing it.
# The command's allowed-tools pre-approves this one script, so no other python3 call runs without the user's approval.
exec python3 "$(dirname "$0")/guardrails/skill_scan.py" "$@"
