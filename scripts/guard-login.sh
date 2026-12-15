#!/bin/sh
# /drex:guard-login: the command gate's device sign-in, its status, or sign-out.
# The command's allowed-tools pre-approves this one script, so no other python3 call runs without the user's approval.
exec python3 "$(dirname "$0")/guardrails/login.py" "$@"
