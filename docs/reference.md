# Reference

The skills run these scripts for the agent. This page is for people who want to run them by hand, review what they do, or work on this repository.

## The helper

`scripts/drex.py` needs Python 3.9 or newer and nothing else. It only talks to `https://console.nace.ai`, ignores proxy settings, refuses redirects, and never prints, saves, or forwards the key. It reads the key from `DREX_API_KEY`.

| Command | What it does | Cost |
| --- | --- | --- |
| `python3 scripts/drex.py check --no-input` | Confirms the key works | Free |
| `python3 scripts/drex.py models --no-input` | Lists the current model ids | Free |
| `python3 scripts/drex.py judge --input request.json` | Sends one request and prints the response JSON. Reads standard input when `--input` is left out | Billed per input token |
| `python3 scripts/drex.py run -- claude` | Asks for the key at a hidden prompt and starts the command with it set. Saves nothing | Free |

A request names a model, a `state`, and its questions:

```json
{
  "model": "drex-latest",
  "state": "I was charged twice for my March invoice. Please refund one charge.",
  "questions": {
    "wants_refund": {"type": "noul", "instructions": "Is the customer asking for a refund?"}
  }
}
```

`judge` checks the request before sending it: a `drex-` model id is required, 1 to 512 questions, valid question shapes, and at most 4 MiB for `state` and `questions` together. It checks that every answer came back in the requested shape, and it warns on standard error when a different model answered than the one requested. It does not retry. It exits `0` on success, `1` on any error with a one-line reason on standard error, and `130` when cancelled. Error messages never repeat the key, the request, or the server's reply.

## The scan

```bash
python3 skills/drexify/scripts/drexify.py scan --repo /path/to/repo --save /tmp/drex-map.json
python3 skills/drexify/scripts/drexify.py scan --from /tmp/drex-map.json --group 1
python3 skills/drexify/scripts/drexify.py check report.md --repo /path/to/repo --fix
```

`scan` lists candidate functions: model calls, calls to the repository's own model wrappers, rerankers, fuzzy matching, and decision-named functions built on labels, keyword rules, or regexes. Wrappers are learned from files that import a model library or name an inference path such as `/chat/completions`. A short wrapper name such as `ask` counts only when it is called through its module, as in `llm.ask(`, or imported from it. The scan skips tests, fixtures, examples, vendored code, and database migrations. `--save` writes the map, and `--from` reads it back for one group or area without searching again. `check` verifies a written report: the headline counts, every `path:line` pointer, and the coverage line.

The candidate list is a checklist, not the answer. The agent opens every candidate and the code around it and decides what counts, using the rules in the `drexify` skill. The scan reads files locally, skips files over 1 MB, and never calls a model or the network.

Measured on this release, on an Apple silicon laptop:

| Measure | Result |
| --- | --- |
| Known decision sites on the candidate list, 21 pinned open-source repositories | 130 of 153 |
| Known sites in a flagged file | 146 of 153 |
| Scan time, LangChain (1,782 files scanned) | about 8 seconds |
| Scan time, Dify (6,329 files scanned) | about 15 seconds |

## Develop

```bash
python3 -m unittest discover -s tests -v
cursor-agent -p --plugin-dir . "List the skills and hooks loaded from the drex plugin"
DREX_TEST_CLAUDE=1 python3 -m unittest tests.test_claude_install -v
claude plugin validate .
python3 evals/drexify/recall.py --cache /tmp/drexify-oss
python3 evals/guardrails/score.py --answers evals/guardrails/baselines/drex-latest-2026-12-10.jsonl
python3 evals/guardrails/score.py --gate evals/guardrails/gate.py:layers --policy-threshold 0.7 --answers evals/guardrails/baselines/gate-drex-latest-2026-12-10.jsonl
python3 evals/guardrails/adapters.py --answers evals/guardrails/baselines/gate-drex-latest-2026-12-10.jsonl --opencode ../drex-opencode
```

- The unit tests are offline. They never call Drex, a model, or the network, and CI runs them on Python 3.9 to 3.14.
- `DREX_TEST_CLAUDE=1` installs the plugin into a temporary Claude Code profile and checks that the `make_default` choice reaches the session hook. It needs the `claude` CLI and never calls a model.
- `recall.py` checks out the pinned repositories in `evals/drexify/known_sites.json`, about 3.5 GB of shallow clones, runs the scan on each, and reports how many known sites are on the candidate list. Add `--strict` to fail when any known site is missing. Save a report with `--json` and pass it to a later run as `--baseline` to list the sites the new scan lost and the change in candidate counts. It exits 1 when a site was lost.
- `evals/guardrails/adapters.py` runs the same set through each agent's adapter (Claude Code, Codex and, with `--opencode`, the OpenCode plugin) from stored answers, and fails when an adapter's outcome differs from Claude Code's. A change to `check.py`, `tools.py` or an adapter reruns it.
- `evals/guardrails/score.py` scores a command gate on the labelled guardrails set (routine calls stopped, unasked risky calls allowed, asked-for calls stopped, policy rows missed, a threshold sweep, ask latency). It reads stored answers and never calls Drex unless a gate's `ask` is passed with `--ask`. [Its README](../evals/guardrails/README.md) has the labels and the baseline.
- The command gate's code is ported from Intern (`nace-ai/intern` at `960ca230`, under MIT by permission of Nace AI). A change to its fixed rules, its questions or what counts as read-only lands in both repositories, and both run `evals/guardrails`. Rerun the live answers with `DREX_API_KEY` set and `--ask --repeats 2` when the questions, the state or the model change.
- `evals/done_gate/` measures the done-gate on stops from your own Claude Code transcripts: `extract.py` reads every stop the way the hook does, `score.py` asks Drex about each and reports how often finished and unfinished stops are blocked. The stops hold your sessions' content, so the set is not in the repository. [Its README](../evals/done_gate/README.md) has the steps and the numbers.
- `evals/skill_scan/` measures the skill scan on 2,459 labelled skills, MCP tools and skill shell commands: public skills and MCP servers against known-malicious skills (MalSkillBench's wild split) and poisoned MCP tools (MCPTox). `build.py` fetches the pinned sources and `score.py` scores the stored answers or asks Drex again. The texts are not in the repository. [Its README](../evals/skill_scan/README.md) has the sources, the bar and the numbers.
- The `Scan recall` workflow runs that comparison against the base branch on every pull request that changes the scanner or the answer key.

Layout:

| Path | What it is |
| --- | --- |
| `skills/drex-for-harness/SKILL.md` | How to design, call, and verify Drex decisions |
| `skills/drexify/SKILL.md` | How to scan, count, report, and migrate decision sites |
| `skills/drexify/scripts/drexify.py` | The scanner and report checker |
| `scripts/drex.py` | The hosted Drex helper |
| `scripts/session-context.sh`, `hooks/hooks.json` | The Claude Code hook that reports the `make_default` choice to the agent |
| `scripts/guard-hook.sh`, `scripts/guardrails/` | The command gate, off unless turned on. `check.py` is its one entry point (one call as JSON on stdin, allow, ask or deny on stdout); `hook.py` (Claude Code), `codex.py` (Codex, installed by `codex_install.py`), `openhands.py` (OpenHands, installed by `openhands_install.py`) and the `@nace-ai/drex-opencode` plugin call it, and `tools.py` maps each agent's tools to the gate's. `shell.py` and `rules.py` are ported from Intern's guard, `judge.py` holds the questions and thresholds, and `login.py` is the device sign-in behind `commands/guard-login.md`. `wrong.py`, behind `commands/guard-wrong.md`, keeps the "this was wrong" counts (`stopped`, `missed`) that `check.py` sends in `X-Nace-Gate-Wrong` with its next Drex request |
| `scripts/done-hook.sh`, `scripts/guardrails/done.py`, `done_hook.py` | The done-gate: a Stop hook, off unless `done_gate` is on. `done.py` reads the stop from the transcript and holds the questions and thresholds, and `done_hook.py` decides |
| `scripts/skill-hook.sh`, `scripts/guardrails/skill_scan.py`, `skill_hook.py`, `npm/skill-scan/` | The skill scan. `skill_scan.py` holds the three questions and thresholds and is the install-time check behind `commands/skill-scan.md` and the `@nace-ai/drex-skill-scan` npx wrapper; `skill_hook.py` is the `PreSkillShellCommand` hook, off unless `skill_scan` is on |
| `scripts/guard-login.sh`, `guard-wrong.sh`, `skill-scan.sh` | The scripts the three slash commands run. Each command's `allowed-tools` pre-approves its own script and nothing else: the plugin directory refuses a broad grant such as `Bash(python3:*)` and checks only shell scripts |
| `.claude-plugin/` | The Claude Code plugin and marketplace manifests. The `api_key` setting is `sensitive`: Claude Code keeps it in its credential store and exports it to the plugin's hooks only, as `CLAUDE_PLUGIN_OPTION_API_KEY`, which `credential.py` reads before `DREX_API_KEY` |
| `.cursor-plugin/plugin.json` | The Cursor plugin: the two skills only. It names an empty hooks object and command list, because Cursor otherwise loads `hooks/hooks.json` and `commands/` and runs the Claude-only hooks. Keep its `name`, `version` and `license` equal to the Claude manifest's |
| `assets/icon.png` | The listing icon for the Claude plugin directory (square PNG, 512 px; the directory keeps the first one it sees) and the Cursor plugin. The directory's copy sits at `.claude-plugin/icon.png` |
| `tools/claude_directory.py`, `.github/workflows/claude-directory.yml` | The Claude plugin directory reads the `claude-directory` branch, not `main`: it refuses a plugin folder that also holds tests, evals, the npm package or other agents' adapters. Each push to `main` rebuilds that branch with the plugin alone, following the hooks, commands and skill helper to the scripts they run. `python3 tools/claude_directory.py list` prints what goes in |
| `evals/drexify/` | The recall eval and its answer key |
| `evals/guardrails/` | The guardrails test set, its runner and stored Drex answers |
| `evals/done_gate/` | The done-gate's stop extractor and runner |
| `evals/skill_scan/` | The skill scan's labelled set builder, stored answers and runner |
| `tests/` | Unit tests and the opt-in Claude install test |
