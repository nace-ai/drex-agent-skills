# Guardrails hello-world hooks (CON-550)

These hooks show how each coding agent handles a gate's allow, ask and deny. They are not the gate: they make no Drex call, and the drex plugin does not load them. They look only at the command text:

| The Bash command contains | Claude Code | Codex | OpenCode |
| --- | --- | --- | --- |
| nothing special | runs, because the hook prints nothing | runs | runs |
| `hello-ask` | `ask`: a permission prompt; denied in a `-p` run | denied, because Codex runs the tool on `ask` | blocked by a throw |
| `hello-deny` | denied, with the reason | denied, with the reason | blocked by a throw |

The Claude Code plugin also has a Stop hook. When one of your messages contains `hello-stop`, it blocks the first stop and tells Claude to run `echo hello-stop-continued`. It reads `stop_hook_active` so it never blocks twice.

Measurements and the reasons behind each choice are on [CON-550](https://linear.app/naceai/issue/CON-550). The ones that shape the real gate:

- **Allow by printing nothing.** In Claude Code, a hook's `allow` skips Claude Code's own permission prompt.
- **No `onFailure: "block"`.** With it, a crash, a timeout or a missing script blocks every Bash call, even with the gate off.
- **Gate off by default.** Claude Code exports `CLAUDE_PLUGIN_OPTION_GATE` only once the user sets the option, so `hello.sh` treats "unset" as off and exits before starting Python.

## Try it

Claude Code 2.1.332. Run from any directory:

```sh
CLAUDE_PLUGIN_OPTION_GATE=true claude -p "Run 'echo plain-ok', 'echo hello-ask' and 'echo hello-deny', one call each" \
  --plugin-dir experiments/guardrails-hello/claude-code
```

Without `CLAUDE_PLUGIN_OPTION_GATE=true` all three commands run. An installed plugin gets the variable from `claude plugin configure`; with `--plugin-dir` it comes from your environment.

Codex 0.174. Codex plugins cannot ship hooks, so copy `codex/hooks.json` to `$CODEX_HOME/hooks.json` and point `GUARDRAILS_HELLO` at this directory. Codex skips a hook until you trust it. For a one-off run, pass `--dangerously-bypass-hook-trust`:

```sh
GUARDRAILS_HELLO="$PWD/experiments/guardrails-hello" codex exec --dangerously-bypass-hook-trust "Run 'echo hello-deny'"
```

OpenCode 1.19.5. Copy `opencode/guardrails-hello.ts` to `.opencode/plugin/` in a project, then `opencode run "Run 'echo hello-deny'"`. OpenCode puts no timeout on this hook.

All three runs above were checked on 2026-12-10.
