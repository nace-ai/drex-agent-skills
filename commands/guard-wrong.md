---
description: Tell Drex the command gate was wrong (a count only); `stopped` or `missed`, or `status`
argument-hint: "stopped|missed|status"
allowed-tools: Bash(sh ${CLAUDE_PLUGIN_ROOT}/scripts/guard-wrong.sh:*)
---

Run this command with the Bash tool, exactly as written, and nothing else:

```
sh ${CLAUDE_PLUGIN_ROOT}/scripts/guard-wrong.sh $ARGUMENTS
```

Report what it printed, word for word. `stopped` means the gate asked about or denied a call it should have let run;
`missed` means it let run a call it should have stopped. If the user gave no argument, ask which of the two they mean,
then run it with that word.

Only a count is kept and sent. Do not add the call, its path, the user's messages or their rules to the command, and do
not send them anywhere.
