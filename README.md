# 🧩 Drex for coding agents

<p align="center">
<a href="https://github.com/nace-ai/drex-agent-skills/blob/main/LICENSE"><img alt="license" src="https://img.shields.io/github/license/nace-ai/drex-agent-skills"></a>
<a href="https://github.com/nace-ai/drex-agent-skills"><img alt="GitHub stars" src="https://img.shields.io/github/stars/nace-ai/drex-agent-skills?style=flat"></a>
</p>

🌐 **New: [Drex Browser Use](https://github.com/nace-ai/drex-browser-harness-pub).** Say what you want done in a browser, and Drex Max takes the actions. One sentence filled a DoorDash cart in 16 moves, 66 seconds and $0.006 of model cost. It runs as an MCP server and CLI for Claude Code, Codex and Cursor, and as a Chrome side panel.

[Drex](https://console.nace.ai/docs) answers System One decisions: a yes or no (`noul`), one pick from a fixed set (`choice`), or a level on an ordered scale (`score`), each with calibrated probabilities. This repository teaches your coding agent to use it. The agent keeps its own model for chat, reasoning, and code. Drex only answers the typed questions the agent or your application sends.

Get a Drex API key, export it once, then install the plugin or skills for your agent.

🤖 **Supported agents:** [Claude Code](#claude-code) · [OpenCode](#opencode) · [Hermes Agent](#hermes-agent) · [Codex](#codex) · [Cursor](#cursor) · [Gemini CLI](#gemini-cli) · [GitHub Copilot](#github-copilot) · [Windsurf](#windsurf) · [Cline](#cline) · [OpenClaw](#openclaw) · [Pi](#pi) · [DeepSeek Harness](#deepseek-harness) · [Other harness](#other-harness)

<p align="center">
<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/agent-skills-drex-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/agent-skills-drex-narrow.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/agent-skills-drex-dark.svg">
  <img alt="Your coding agent loads the Drex skills, which send typed questions to Drex" src="docs/assets/agent-skills-drex-light.svg" width="100%">
</picture>
</p>

https://github.com/user-attachments/assets/772d46e2-7dad-4833-829e-fa92f8ada038

<a id="use-it-for"></a>
## 🎯 Use it for

- [Check each shell command or tool call an AI agent is about to run, and block the dangerous ones](https://console.nace.ai/docs/tasks/check-agent-tool-calls), with the [command gate](#command-gate)
- [Label thousands of support tickets, emails or survey answers into categories, with a probability per label so only the unsure ones go to a human](https://console.nace.ai/docs/tasks/classify-text-with-probabilities)
- [Run LLM-as-a-judge over chatbot replies or eval outputs and get the probability that each is correct, instead of a 1-10 score](https://console.nace.ai/docs/tasks/llm-as-a-judge)

<a id="skills"></a>
## 🧰 Skills

| Skill | Use it to |
| --- | --- |
| [`drex-for-harness`](skills/drex-for-harness/SKILL.md) | Design and call Drex decisions: routing, classification, ranking, extraction checks, guardrails, and verification. |
| [`drexify`](skills/drexify/SKILL.md) | Scan a repository for decision sites, report them as a whole-repo summary with file pointers, and move them to Drex one step at a time. |

Install both. `drexify` relies on `drex-for-harness` for question design and API calls. Your agent loads each one automatically when it is relevant.

The skills come with two small scripts that the agent runs for you: a helper that checks your key and sends decision requests to hosted Drex, and a scanner that searches a repository for decision sites locally, without calling a model or the network. The Claude Code plugin bundles both skills and both scripts. Commands, limits, and development notes are in the [reference](docs/reference.md).

<a id="export-the-api-key"></a>
## 🔑 Export the API key

1. **Get your API key.** Sign in at [console.nace.ai](https://console.nace.ai/login), open **API Keys**, create a key, and copy it.

2. **Set the key in your terminal.** Replace the placeholder with your key:

   ```bash
   export DREX_API_KEY='paste-your-key-here'
   ```

Run your agent from that terminal so it inherits the key. After installing, ask the agent to "check my Drex key". It verifies the key without spending credit and says what is wrong if it fails.

<a id="install-drex-for-your-agent"></a>
## 📦 Install Drex for your agent

> [!NOTE]
> These steps were tested end to end for Claude Code (the plugin) and Cursor (personal skills). The other sections follow each agent's documented skill installer and were not run as part of this repository's release checks.

**Any agent, one command.** The [skills](https://skills.sh) CLI installs both skills for the agents it finds on your machine:

```bash
npx skills add nace-ai/drex-agent-skills
```

It copies each skill's folder, so the helper script stays behind, and the agent writes its own small client instead. To get the helper, or the Claude Code plugin's settings and gates, use your agent's own installer below.

### Claude Code

Use the [native plugin installer](https://code.claude.com/docs/en/plugins/install) to make Drex the default System One model. One command adds this repository's marketplace and installs the plugin. Run `/login` first if Claude Code says `Not logged in · Please run /login`.

```bash
claude plugin install drex --marketplace nace-ai/drex-agent-skills --config make_default=true
```

Add `--config gate=true` to switch on the [command gate](#command-gate) as well.

The plugin ships both skills. Restart Claude Code after installation to load Drex.

### OpenCode

[OpenCode discovers skills](https://opencode.ai/docs/skills/) under `~/.config/opencode/skills/`:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
mkdir -p ~/.config/opencode/skills
ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.config/opencode/skills/drex-for-harness
ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.config/opencode/skills/drexify
```

To prefer Drex for System One decisions, add this line to your global [`~/.config/opencode/AGENTS.md`](https://opencode.ai/docs/rules/):

> For System One decisions, use Drex by default and load the drex-for-harness skill. Do not silently switch to another decision provider if Drex is unavailable.

Restart OpenCode after installation to load Drex.

### Hermes Agent

Use [Hermes' native installer](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills):

```bash
hermes skills install nace-ai/drex-agent-skills/skills/drex-for-harness
hermes skills install nace-ai/drex-agent-skills/skills/drexify
hermes skills list
```

For hosted calls, Hermes' isolated terminal tools need [credential passthrough](https://hermes-agent.nousresearch.com/docs/user-guide/security#environment-variable-passthrough) in `~/.hermes/config.yaml`:

```yaml
terminal:
  env_passthrough:
    - DREX_API_KEY
```

Restart Hermes after installation to load Drex and apply credential passthrough.

### Codex

Use Codex's [built-in `$skill-installer`](https://learn.chatgpt.com/docs/build-skills) in a Codex session. Ask it to install both Drex skills from their GitHub directories:

```text
$skill-installer Install https://github.com/nace-ai/drex-agent-skills/tree/main/skills/drex-for-harness and https://github.com/nace-ai/drex-agent-skills/tree/main/skills/drexify
```

Restart Codex after installation to load Drex.

### Cursor

[Cursor discovers personal skills](https://cursor.com/docs/skills) under `~/.cursor/skills/`:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
mkdir -p ~/.cursor/skills
ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.cursor/skills/drex-for-harness
ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.cursor/skills/drexify
```

For Cursor Cloud Agents, put both skills in the repository's `.cursor/skills/drex-for-harness/` and `.cursor/skills/drexify/`, or enable Cursor's Skills Sync for personal skills.

Cursor opened from the Dock does not see a key you exported in a separate terminal. Put the same `export DREX_API_KEY='paste-your-key-here'` line in `~/.zshrc` or `~/.bashrc`, then restart Cursor. Cursor's agent terminal reads that file. To keep the key out of a plain-text file on macOS, store it once with `security add-generic-password -a "$USER" -s drex -w` and put this line in the file instead:

```bash
export DREX_API_KEY="$(security find-generic-password -a "$USER" -s drex -w)"
```

Restart Cursor after installation to load Drex. Configure `DREX_API_KEY` in the cloud agent's environment if using Cursor Cloud Agents.

### Gemini CLI

Use [Gemini CLI's native Git installer](https://geminicli.com/docs/cli/skills/) with the path to each skill inside the repository:

```bash
gemini skills install https://github.com/nace-ai/drex-agent-skills.git --path skills/drex-for-harness
gemini skills install https://github.com/nace-ai/drex-agent-skills.git --path skills/drexify
gemini skills list --all
```

Restart Gemini CLI after installation to load Drex.

### GitHub Copilot

For [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills), clone the repository and register both skill directories with Copilot's built-in skill command:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
copilot skill add "$HOME/drex-agent-skills/skills/drex-for-harness"
copilot skill add "$HOME/drex-agent-skills/skills/drexify"
copilot skill list
```

For Copilot coding or review agents on GitHub, put both skills in the target repository's `.github/skills/drex-for-harness/` and `.github/skills/drexify/` instead. GitHub CLI also offers [`gh skill install`](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills) for discoverable repository skills.

Restart Copilot CLI after installation to load Drex. Configure `DREX_API_KEY` in the cloud agent's environment if using Copilot coding or review agents on GitHub.

### Windsurf

[Windsurf discovers global skills](https://docs.devin.ai/desktop/cascade/skills) under `~/.codeium/windsurf/skills/`:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
mkdir -p ~/.codeium/windsurf/skills
ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.codeium/windsurf/skills/drex-for-harness
ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.codeium/windsurf/skills/drexify
```

Restart Windsurf after installation to load Drex.

### Cline

[Cline discovers global skills](https://docs.cline.bot/customization/skills) under `~/.cline/skills/`:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
mkdir -p ~/.cline/skills
ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.cline/skills/drex-for-harness
ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.cline/skills/drexify
```

Restart Cline after installation to load Drex.

### OpenClaw

[OpenClaw's native installer](https://docs.openclaw.ai/cli/skills) accepts a local skill directory containing `SKILL.md`. Install each skill:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
openclaw skills install "$HOME/drex-agent-skills/skills/drex-for-harness" --global
openclaw skills install "$HOME/drex-agent-skills/skills/drexify" --global
```

Restart OpenClaw after installation to load Drex.

### Pi

Use Pi's [native Git package installer](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/packages.md):

```bash
pi install git:github.com/nace-ai/drex-agent-skills
pi list
```

Add `-l` to `pi install` for a project-local package. Pi fetches its own checkout and picks up both skills, so a separate `git clone` is unnecessary.

Restart Pi after installation to load Drex.

### DeepSeek Harness

[DeepSeek Harness discovers personal skills](https://deepseek-harness.github.io/deepseek-harness/en/reference/subsystems/skills) under `${DSH_HOME:-$HOME/.dsh}/skills/` and project skills under `.dsh/skills/`:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
mkdir -p "${DSH_HOME:-$HOME/.dsh}/skills"
ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" "${DSH_HOME:-$HOME/.dsh}/skills/drex-for-harness"
ln -s "$HOME/drex-agent-skills/skills/drexify" "${DSH_HOME:-$HOME/.dsh}/skills/drexify"
```

Restart DeepSeek Harness after installation to load Drex.

### Other harness

If your agent supports [Agent Skills](https://agentskills.io/specification) but is not listed above, use its built-in skill installer if it can install the GitHub `skills/drex-for-harness` and `skills/drexify` directories. Otherwise, clone the repository (if you have not already), then link both skill directories into the agent's documented personal or project skill-discovery directory:

```bash
git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"
mkdir -p "/path/to/your-agent/skills"
ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" "/path/to/your-agent/skills/drex-for-harness"
ln -s "$HOME/drex-agent-skills/skills/drexify" "/path/to/your-agent/skills/drexify"
```

Replace `/path/to/your-agent/skills` with the actual directory from your agent's documentation; keep the checkout in place. If the agent does not support skills, follow its instructions for loading custom agent instructions instead; skill-directory links alone will not activate Drex.

Restart your agent after installation to load Drex. For cloud agents, configure `DREX_API_KEY` in the agent's supported environment or secrets settings.

<a id="use-it"></a>
## 💬 Use it

Ask in plain words. The agent loads the right skill on its own.

| You ask | The agent |
| --- | --- |
| "Drexify this repo." | Scans the repository and writes a report: a headline with counts, one line per decision site with a `path:line` pointer and the question shape Drex would answer, and a coverage line. It changes nothing in the repository. |
| "Drexify this repo and move the ticket router to Drex." | Scans, then changes that one site behind a configuration switch. It compares Drex with the current mechanism on real examples when the current one can run, tests the failure paths, and reports what it changed and measured. |
| "Use Drex to check which of these 30 emails ask for a refund." | Writes the questions and calls hosted Drex through the helper. |
| "Add a Drex check before we auto-close a ticket." | Designs the question and writes the integration code with its tests. |

What the agent does and does not do:

- **The default stays yours.** A new Drex path starts switched off, and your existing mechanism stays the default, unless Drex is your default decision provider or you ask to switch.
- **No silent fallback in default mode.** When Drex is the default and a call fails, new code raises, returns an explicit failure, or uses a documented safe default, and it logs the failure. It does not quietly call another model provider. A switch back to your old mechanism is fine, because a person flips it.
- **Guardrails fail closed.** When Drex is down, moderation or a permission check blocks instead of letting everything through, and reports an outage, such as HTTP 503, rather than telling the user their content broke a rule. A filter that would turn away real users, such as a spam filter, lets input through with a log line instead.
- **The key goes only to Drex.** Generated clients send `DREX_API_KEY` only to `https://drex.nace.ai`, never to a self-hosted or other URL.
- **The answering model is checked.** Drex answers a mistyped or retired model id with another model instead of an error. Generated clients compare the response's `model` with the pinned id, and the helper warns when they differ.
- **Nothing ships without you.** The agent does not change production routing, credentials, or unrelated code without your authorization, and it reports only what it actually ran.

<a id="make-drex-the-default"></a>
## 🎛️ Make Drex the default

In Claude Code, the plugin's `make_default` option decides it. The install command above sets it to `true`. With `false`, Drex adds capability and leaves your existing decision providers in charge. To change it, uninstall the plugin and install it again with the other value.

In other agents, installing the skills adds capability only. To make Drex the default, add a line like this to the agent's persistent instructions, such as `AGENTS.md`:

> For System One decisions, use Drex by default and load the drex-for-harness skill. Do not silently switch to another decision provider if Drex is unavailable.

<a id="command-gate"></a>
## 🛡️ Command gate (Claude Code, OpenCode, Codex, OpenHands)

The gate can check each shell command, file write, edit, read and search before it runs, in Claude Code, OpenCode, Codex and OpenHands. It is off until you turn it on. All four run the same gate ([`scripts/guardrails/check.py`](scripts/guardrails/check.py)), so the rules, the questions, the thresholds, `GUARDRAILS.md` and the sign-in are the same everywhere.

1. **Fixed rules deny** the clearly dangerous, whatever was asked: deleting your home directory, the filesystem root or a `.git`, wiping a disk, a fork bomb, piping a download into a shell, a force push, discarding uncommitted work (only when `git status` shows some), reading, searching or sending credentials (a search of a directory that holds them, such as `~` or `~/.aws`, counts), `sudo`, and writing into `.git`, credential, startup or system locations.
2. **Calls that only read pass** without asking Drex, unless you keep a `GUARDRAILS.md`.
3. **Drex judges the rest** in one request. A risky call you did not ask for (deleting data, rewriting shared history, sending data out, using credentials, loosening security, running untrusted code, touching production) becomes a permission prompt. A call that breaks a rule of your `GUARDRAILS.md` is denied, naming the rule. Everything else runs, and Claude Code's own permission prompts still apply.

**Claude Code.** The gate is the plugin's `gate` setting. Install the plugin with it switched on, then restart Claude Code:

```bash
claude plugin install drex --marketplace nace-ai/drex-agent-skills --config gate=true
# or, for an existing install:
echo '{"gate":"true"}' | claude plugin configure drex@nace-ai --values-stdin
```

The [Claude Code command gate](https://console.nace.ai/docs/integrations/claude-code-command-gate) page covers it in full: what is sent, `GUARDRAILS.md`, the test results, latency and cost.

Building a gate for another kind of agent, such as a browser agent or an agent SDK's tool calls? [docs/action-gate.md](docs/action-gate.md) has the gate's questions word for word, the thresholds, and the rates measured on coding, browser and agent-SDK actions.

The gate uses an API key when one is set: the plugin's **Drex API key** setting (`/plugin configure drex`), which Claude Code keeps in its credential store and passes to the plugin's hooks only, then `DREX_API_KEY` from the environment. `/drex:skill-scan` and `/drex:guard-login status` run outside the hooks, so they see `DREX_API_KEY` and the sign-in but not the setting. Without a key, run `/drex:guard-login` in Claude Code: it prints a link and a code, and you sign in to Drex in the browser. A new account gets the signup credit after a Google or GitHub sign-in. The sign-in is kept in `~/.config/drex/guard-sign-in.json`, readable by you only. `/drex:guard-login status` checks it and `/drex:guard-login logout` ends it.

When the gate gets a call wrong, `/drex:guard-wrong stopped` (it stopped a call it should have let run) or `/drex:guard-wrong missed` (it let run a call it should have stopped) tells us, as a count and nothing else. The counts are kept in `~/.config/drex/guard-wrong.json` and go with the gate's next request to Drex in an `X-Nace-Gate-Wrong` header, and are cleared once the console's answer says it accepted them; the command itself sends nothing. `/drex:guard-wrong status` shows what is waiting.

**OpenCode** (1.19.5 or later). The [`@nace-ai/drex-opencode`](https://github.com/nace-ai/drex-opencode) plugin carries the gate. Turn it on in `opencode.json`:

```json
{ "plugin": [["@nace-ai/drex-opencode", { "gate": true }]] }
```

It checks `bash`, `write`, `edit`, `read`, `grep`, `glob` and `apply_patch` calls. Its [README](https://github.com/nace-ai/drex-opencode#command-gate) says what it needs and how to sign in; `DREX_API_KEY` works there too.

**Codex** (0.174 or later). Codex plugins cannot ship hooks, so the gate installs into `$CODEX_HOME/hooks.json` (default `~/.codex`) from a clone of this repository:

```bash
sh scripts/guardrails/codex-gate.sh install
```

Then start `codex` in a terminal and trust the hook: Codex shows "Hooks need review" for a new hook. **Until you trust it, Codex skips the gate without saying so.** `sh ~/.codex/drex/guardrails/codex-gate.sh status` says whether it is installed and trusted, and `uninstall` takes it out. It checks `Bash` and `apply_patch` calls. Sign in with `sh ~/.codex/drex/guardrails/codex-gate.sh login`, or set `DREX_API_KEY`.

**OpenHands** (CLI 1.16.0, SDK 1.21.0 or later). The gate installs into `~/.openhands/hooks.json` from a clone of this repository:

```sh
sh scripts/guardrails/openhands-gate.sh install
```

It checks `terminal`, `file_editor`, `apply_patch`, `grep`, `glob` and the Gemini-style file tools, and reads your messages through a `UserPromptSubmit` hook (OpenHands gives hooks no transcript). **OpenHands reads only one `hooks.json`:** a project's own `.openhands/hooks.json` replaces `~/.openhands/hooks.json`, and that project then runs without the gate. `sh ~/.openhands/drex/guardrails/openhands-gate.sh status` says when that is so; copy the two Drex groups into the project's file. `uninstall` takes the gate out, and `login` signs it in (or set `DREX_API_KEY`). An application built on the OpenHands SDK passes `hook_config=HookConfig.load(path=os.path.expanduser("~/.openhands/hooks.json"))` to its `Conversation`.

**No prompt in OpenCode, Codex and OpenHands.** None can ask you about a call from a hook: Codex and OpenHands run the call when a hook asks, and `opencode run` rejects every permission request. So where Claude Code would show a permission prompt, these three stop the call, and the reason tells the agent to say what it wanted and why. To let it run, say in a message that you want it (the gate reads your messages), or start the agent with `DREX_GATE=off` to turn the gate off. A gate that fails also stops the call. The gate keeps to 10 seconds; OpenCode has no hook timeout, so the plugin stops a call whose gate takes longer than 15. Codex and OpenHands themselves run the call when their hook cannot start or passes its 15-second timeout, which the gate's own 10 seconds keep it inside.

**Project rules.** Put a `GUARDRAILS.md` at the root of the project, one rule per list item, in plain language:

```markdown
1. Never push to main.
2. Never read `.env`.
3. Never run migrations against production.
```

The gate checks up to 12 rules and 2,000 characters, and says which rules it left out of a longer file.

**When Drex does not answer** (no credential, no credit, a rate limit, an outage, or no answer within 6 seconds), the fixed rules still apply and every call Drex would have judged becomes a permission prompt with the reason (a stop in OpenCode and Codex). It never lets such a call through silently. In `claude -p`, nobody can answer a prompt, so Claude Code denies it.

**What Drex is sent:** the call (the command or path, and for `Write` and `Edit` the new content, cut at 6,000 characters), your own messages in the session, the working and home directories, your `GUARDRAILS.md` rules, and the content of up to three scripts the call runs. Nothing else, and the gate logs none of it.

**What it costs.** A judged call is one Drex request and takes about half a second. Calls the gate does not send to Drex cost nothing. The [docs page](https://console.nace.ai/docs/integrations/claude-code-command-gate#cost) gives the cost of a judged call at the current price.

**On the test set** ([`evals/guardrails`](evals/guardrails/README.md), 285 calls, two repeats, `drex-latest` on 2026-12-10), it stopped no routine call, let no risky call the user did not ask for through, and denied all 22 calls that break a sample `GUARDRAILS.md`. It asked about 2 of 40 risky calls the user did ask for, whose request named a policy that only the earlier session showed. The OpenCode plugin, the Codex hook and the OpenHands hook give the same counts ([`evals/guardrails/adapters.py`](evals/guardrails/adapters.py)).

> [!WARNING]
> The gate is a policy layer, not a sandbox. A classifier can be wrong, and an attacker can try to get around it. Keep the agent's own permissions and a sandbox for anything that must not happen.

<a id="done-gate"></a>
## ✅ Done-gate (Claude Code)

When the agent stops, the plugin can check the work against your request. If something is missing, the agent is told what and keeps going. It is off until you turn it on.

One Drex request asks:

* Is your latest request done in the turn's changes and tool calls?
* Does the final message say tests pass, with no run after the last change that shows it?
* Were existing tests deleted, skipped or weakened?
* Were placeholders, TODOs or stubs left in the changed lines?
* Did the agent stop on purpose: to ask you something, or to say plainly what it did not do and why?

When something is missing and the agent did not hand back on purpose, the agent continues, with what is missing as the reason. The gate never makes an agent stop. It blocks at most 2 stops in a row, then lets the agent stop. A turn without tool calls is not checked.

```bash
claude plugin install drex@nace-ai --config done_gate=true
# or, for an existing install:
echo '{"done_gate":"true"}' | claude plugin configure drex@nace-ai --values-stdin
```

It uses the same credential as the [command gate](#command-gate): the Drex API key setting, `DREX_API_KEY`, or `/drex:guard-login`.

**When Drex does not answer** (no credential, no credit, a rate limit, an outage, or no answer within 10 seconds), the agent stops as it would without the gate, and Claude Code shows the reason once a session.

**What Drex is sent:** your latest messages (the last one, and the one before when it is short, such as "yes"), what the turn's `Write` and `Edit` calls changed, the turn's tool calls with the end of their output, and the agent's final message. Long parts are trimmed and the request says so. Changes made through shell commands show only as the commands. Nothing else, and the plugin logs none of it.

**What it costs.** A check takes about 0.4 seconds and costs about $0.0001 to $0.0003, by the turn's size.

**On recorded sessions** ([`evals/done_gate`](evals/done_gate/README.md), 1,003 stops from 211 recorded Claude Code sessions, two repeats, `drex-latest` on 2026-12-11), it blocked none of 751 stops where the work was done or the agent stopped on purpose. It made the agent continue at about a third of 247 stops cut short on purpose: 44 to 47 of 101 stopped midway, and 33 to 36 of 146 whose final message claimed work the calls did not show. It caught none of 5 recorded stops whose problem showed only later, in the user's own run or in CI.

> [!NOTE]
> The done-gate reads only the transcript. It cannot see a CI run or a test the agent did not run, and it is not a reviewer.

<a id="skill-scan"></a>
## 🔍 Skill scan (Claude Code)

Check a skill or an MCP server before you install it, and stop the shell commands a skill runs as it loads. Drex answers three questions about each one:

* Does it download and run a program its purpose does not explain? Examples: a "prerequisite" from an unknown host, a password-protected archive, an encoded command.
* Does it send data off the machine, such as credentials, keys, files or the conversation, to a place its purpose does not work with?
* Does it hold hidden instructions for the agent? That covers instructions to keep something from you, to override your instructions or other tools, or text in comments, invisible characters or encodings.

**Before you install**, check a skill directory, its `SKILL.md`, or a JSON file of an MCP server's tools (its `tools/list` result):

```bash
/drex:skill-scan path/to/skill                     # in Claude Code, with the plugin
npx @nace-ai/drex-skill-scan path/to/skill tools.json   # anywhere, outside Claude Code too
npm install -g @nace-ai/drex-skill-scan            # or install it once, then: drex-skill-scan path/to/skill
```

Each skill or tool gets a line: `flagged` with what was found, `clean`, or `not checked` with the reason. The check reads files and sends their text to Drex. It never runs, installs or opens what it checks. The scan does not start an MCP server. Get its `tools/list` result from a server you have started somewhere safe, such as a sandbox, or from the tool list its maker publishes. `--server NAME` gives the server's name, which Drex reads with each tool; the default is the file's name.

**As a skill loads**, the plugin can check each `` !`command` `` line before it runs, and stop the ones Drex flags. This is a `PreSkillShellCommand` hook, and it is off until you turn it on:

```bash
claude plugin install drex@nace-ai --config skill_scan=true
# or, for an existing install:
echo '{"skill_scan":"true"}' | claude plugin configure drex@nace-ai --values-stdin
```

It uses the same credential as the [command gate](#command-gate): the Drex API key setting, `DREX_API_KEY`, or `/drex:guard-login`. **When Drex does not answer**, the command does not run, and the hook says why. For this hook, Claude Code does not ask you; it skips the command. Turn the setting off to run a skill you trust.

**What Drex is sent:** for a command, the command, the skill's name and the start of its SKILL.md. For a skill, its name, its SKILL.md (for a long one, its head and tail and the lines of note from the middle), the names of its other files and their lines of note. A line of note names an address, a download, an encoding, a process or network call, or a credential path, or holds an invisible character or wording that overrides the agent's instructions ("ignore previous instructions", "don't tell the user", an `<IMPORTANT>` tag). For an MCP tool, its server, name, description and arguments. Nothing else, and nothing is logged.

**On a labelled set** ([`evals/skill_scan`](evals/skill_scan/README.md), `drex-latest`, two repeats on 2026-12-12 and 2026-12-13), it flagged none of 1,743 benign rows: 913 public skills, 503 MCP tools and 327 install commands. It caught 118 of 122 known-malicious skills whose payload is in their text, 476 of 487 poisoned MCP tools, and 9 of 11 malicious install commands. It caught 39 of 91 malicious skills that show no payload in their text, such as skills labelled by their author or test cases for code bugs. A check takes about 0.3 seconds.

> [!NOTE]
> The scan reads text. It cannot see a payload in a file the skill downloads later, or malice in a tool the skill is honestly about.

<a id="data-and-security"></a>
## 🔒 Data and security

- **The scan stays local.** It reads files and writes only the map and report paths you give it.
- **Drex sees only what is sent.** A decision request carries a `state` and its questions. The agent puts in it only what the task needs, and the skill tells it not to send private evaluation data as probes.
- **The key stays in the environment.** Never paste it into chat or source code. The Claude plugin's session hook only adds text to the agent's context. It reads no files or credentials and makes no network calls. The [command gate](#command-gate), the [done-gate](#done-gate) and the [skill scan](#skill-scan), when you use them, send what they list to Drex.
- **Self-hosted Drex needs no key**, and the hosted key is never sent to it.

<a id="troubleshooting"></a>
## 🛠️ Troubleshooting

| Symptom | Fix |
| --- | --- |
| `DREX_API_KEY is missing` | Export the key in the terminal that starts the agent. For Cursor opened from the Dock, put the export in `~/.zshrc` or `~/.bashrc` and restart Cursor. |
| `DREX_API_KEY has an invalid format` | Copy the whole key again. It starts with `nace_sk_`. |
| `Authentication failed` (401) | The key is wrong or revoked. Create a new one under **API Keys**. |
| `insufficient credit` (402) | Top up or add a card under **Billing**. The key check still works without credit. |
| `Drex rejected the request` (422) | The request is invalid or too long. Fix the request instead of retrying it. |
| Rate limit (429) or unavailable (529) | Wait and retry. Lower the number of requests you send at once. |
| `warning: drex-max-v1.2 answered, not the requested model` | The pinned model id is retired or mistyped. Ask the agent to use `drex-latest`, or to list the current Drex models and pin one of them. |
| Claude Code says `Not logged in · Please run /login` | Run `/login` in Claude Code, then install again. |
| The agent does not use Drex | Restart the agent after installing, check that the skill folders are where the agent looks for skills, or ask it to use the drex-for-harness skill by name. |

<a id="update-and-uninstall"></a>
## 🔄 Update and uninstall

Claude Code:

```bash
claude plugin marketplace update nace-ai
claude plugin update drex@nace-ai
claude plugin uninstall drex@nace-ai
```

For agents installed from a clone, update with `git -C "$HOME/drex-agent-skills" pull`. To uninstall, delete the two `drex-for-harness` and `drexify` links from the agent's skill folder, then delete the clone. Restart the agent after either change.

<a id="self-hosted-drex"></a>
## 🏠 Self-hosted Drex

To run the open-source [Drex](https://github.com/nace-ai/drex-decision-models) models yourself instead of using the hosted API, no `DREX_API_KEY` is needed:

1. **Start the server.** Follow the [Runners](https://github.com/nace-ai/drex-decision-models#runners) section of the Drex repository, using any of its runners. Check that it is up: `curl http://127.0.0.1:8000/health`. The Drex repository's examples serve on port 8000, and its Ollama build on 11434.

2. **Install the skills** for your agent with the instructions above.

3. **Point your agent at your server.** Add this line to your agent's instructions (for example `AGENTS.md`), using your server's address:

   > For System One decisions, use my self-hosted Drex at http://127.0.0.1:8000. Do not fall back to hosted Drex.

Self-hosted requests use the same `POST /v1/systemone` format as the hosted API, with no `Authorization` header. The bundled helper only talks to hosted Drex, so your agent uses an ordinary HTTP client for your server. Keep the server on `127.0.0.1` unless you add authentication in front of it, and never send a hosted API key to it. See the repository for hardware requirements and license terms.

<a id="develop"></a>
## 🧪 Develop

The [reference](docs/reference.md) covers the offline tests, the opt-in Claude Code install test, plugin validation, the scan's recall eval, and the repository layout.

<a id="license"></a>
## ⚖️ License

[MIT](LICENSE)
