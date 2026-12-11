---
description: Sign the Drex command gate and done-gate in to Drex (device sign-in), or check or end the sign-in
argument-hint: "[status|logout]"
allowed-tools: Bash(python3:*)
---

Run this command with the Bash tool, exactly as written, and nothing else:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guardrails/login.py" $ARGUMENTS
```

With no argument it starts a sign-in: show the user the link and the code it prints, word for word, and tell them to
open the link, check that the page shows the same code, sign in and approve. The gate picks the sign-in up by itself
once they approve; `/drex:guard-login status` checks it. With `status` or `logout`, report what it printed.

Never ask the user to paste a code, token or key into the chat. If they would rather use an API key, they set
`DREX_API_KEY` in their environment before starting Claude Code; the gate uses it first.
