#!/bin/sh
# /drex:guard-wrong: count a call the command gate got wrong, or show the counts.
# The command's allowed-tools pre-approves this one script, so no other python3 call runs without the user's approval.
exec python3 "$(dirname "$0")/guardrails/wrong.py" "$@"
