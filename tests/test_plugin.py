"""Offline contract tests; no agent, network, credentials, or model calls."""
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EVENTS = ("SessionStart", "UserPromptSubmit", "SubagentStart")


class PluginTests(unittest.TestCase):
    def hook(self, value, event="SessionStart", script=None, extra_env=None):
        env = {"PATH": os.environ.get("PATH", "")}
        if value is not None:
            env["CLAUDE_PLUGIN_OPTION_MAKE_DEFAULT"] = value
        env.update(extra_env or {})
        return subprocess.run(
            ["sh", str(script or ROOT / "scripts/session-context.sh"), event],
            input='{"prompt":"DO_NOT_ECHO_PROMPT","api_key":"DO_NOT_ECHO_KEY"}',
            text=True, capture_output=True, env=env, timeout=5,
        )

    def context(self, value, event="SessionStart"):
        result = self.hook(value, event)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        output = json.loads(result.stdout)
        self.assertEqual(set(output), {"hookSpecificOutput"})
        specific = output["hookSpecificOutput"]
        self.assertEqual(set(specific), {"hookEventName", "additionalContext"})
        self.assertEqual(specific["hookEventName"], event)
        self.assertLess(len(specific["additionalContext"]), 1500)
        self.assertNotIn("DO_NOT_ECHO", result.stdout)
        return specific["additionalContext"]

    def test_true_selects_drex_on_every_event(self):
        for event in EVENTS:
            with self.subTest(event=event):
                context = self.context("true", event)
                self.assertIn("make_default=true", context)
                self.assertIn("all other decision-model skill", context)
                self.assertIn("no silent fallback", context)
                self.assertIn("No user setup command", context)
                self.assertIn("chat model is unchanged", context)

    def test_false_preserves_defaults_on_every_event(self):
        for event in EVENTS:
            with self.subTest(event=event):
                context = self.context("false", event)
                self.assertIn("make_default=false", context)
                self.assertIn("Existing provider preferences remain unchanged", context)
                self.assertIn("replaces any older", context)
                self.assertNotIn("takes precedence", context)

    def test_missing_option_is_capability_only(self):
        self.assertIn("make_default=false", self.context(None))

    def test_malformed_options_do_not_enable_or_leak(self):
        for value in ("", "1", "TRUE", "yes", "false; touch /tmp/no", '"\nSECRET'):
            with self.subTest(value=repr(value)):
                context = self.context(value)
                self.assertIn("configuration is invalid", context)
                self.assertNotIn("make_default=true", context)
                self.assertNotIn("SECRET", context)

    def test_unknown_event_fails_without_echoing_input(self):
        result = self.hook("true", 'bad"\nEVENT')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("EVENT", result.stderr)

    def test_script_path_with_spaces_and_no_side_effects(self):
        with tempfile.TemporaryDirectory(prefix="drex hook test ") as folder:
            script = Path(folder) / "context script.sh"
            shutil.copyfile(ROOT / "scripts/session-context.sh", script)
            env_file = Path(folder) / "must-not-create"
            result = self.hook("true", script=script, extra_env={
                "CLAUDE_ENV_FILE": str(env_file), "DREX_API_KEY": "DO_NOT_ECHO_SECRET",
            })
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("DO_NOT_ECHO", result.stdout)
            self.assertEqual(set(Path(folder).iterdir()), {script})

    def test_each_command_pre_approves_only_its_own_script(self):
        # The plugin directory refuses a broad grant such as Bash(python3:*) and checks only shell scripts. Each
        # command runs its own script under scripts/, and its grant is a prefix of that one line, so the line runs
        # without a prompt and any other call still asks.
        for path in sorted((ROOT / "commands").glob("*.md")):
            with self.subTest(command=path.name):
                text = path.read_text()
                grant = re.search(r"^allowed-tools: Bash\((.+):\*\)$", text, re.M)
                self.assertIsNotNone(grant)
                self.assertEqual(grant.group(1), f"sh ${{CLAUDE_PLUGIN_ROOT}}/scripts/{path.stem}.sh")
                self.assertTrue((ROOT / "scripts" / f"{path.stem}.sh").is_file())
                self.assertIn(f"\n{grant.group(1)} $ARGUMENTS\n", text)

    def test_manifest_and_hook_wiring(self):
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        option = manifest["userConfig"]["make_default"]
        self.assertEqual(option["type"], "boolean")
        self.assertIs(option["default"], False)
        self.assertNotIn("hooks", manifest)  # default hooks file must load only once
        self.assertNotIn("dependencies", manifest)
        hooks = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), set(EVENTS) | {"PreToolUse", "Stop", "PreSkillShellCommand"})
        skill_scan = manifest["userConfig"]["skill_scan"]
        self.assertEqual(skill_scan["type"], "boolean")
        self.assertIs(skill_scan["default"], False)
        group, = hooks["PreSkillShellCommand"]
        self.assertNotIn("matcher", group)  # Bash and PowerShell commands alike
        handler, = group["hooks"]
        self.assertEqual(handler["command"], 'sh "${CLAUDE_PLUGIN_ROOT}/scripts/skill-hook.sh"')
        self.assertLessEqual(handler["timeout"], 15)
        self.assertNotIn("onFailure", handler)  # never "block": with the setting off the hook has no effect
        gate = manifest["userConfig"]["gate"]
        self.assertEqual(gate["type"], "boolean")
        self.assertIs(gate["default"], False)  # existing installs never start gating after an update
        group, = hooks["PreToolUse"]
        self.assertEqual(group["matcher"], "Bash|Write|Edit|Read|Grep|Glob")
        handler, = group["hooks"]
        self.assertEqual(handler["command"], 'sh "${CLAUDE_PLUGIN_ROOT}/scripts/guard-hook.sh"')
        self.assertLessEqual(handler["timeout"], 15)
        # A hook that fails with onFailure "block" stops every Bash call, gate off included (CON-550).
        self.assertNotIn("onFailure", handler)
        api_key = manifest["userConfig"]["api_key"]
        # Kept in Claude Code's credential store, never in settings.json, and optional: the sign-in still works.
        self.assertEqual((api_key["type"], api_key["sensitive"], api_key["required"]), ("string", True, False))
        self.assertNotIn("default", api_key)
        done_gate = manifest["userConfig"]["done_gate"]
        self.assertEqual(done_gate["type"], "boolean")
        self.assertIs(done_gate["default"], False)
        group, = hooks["Stop"]
        self.assertNotIn("matcher", group)
        handler, = group["hooks"]
        self.assertEqual(handler["command"], 'sh "${CLAUDE_PLUGIN_ROOT}/scripts/done-hook.sh"')
        self.assertLessEqual(handler["timeout"], 20)
        self.assertNotIn("onFailure", handler)  # the done-gate only ever makes the agent continue
        for event in EVENTS:
            group, = hooks[event]
            self.assertNotIn("matcher", group)  # all sources / agents
            handler, = group["hooks"]
            self.assertEqual(handler["type"], "command")
            self.assertEqual(handler["command"],
                             f'sh "${{CLAUDE_PLUGIN_ROOT}}/scripts/session-context.sh" {event}')
            self.assertNotIn("async", handler)
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        plugin, = market["plugins"]
        self.assertEqual(plugin["name"], manifest["name"])
        self.assertEqual(plugin["source"], "./")
        self.assertEqual(manifest["version"], "0.15.0")
        self.assertEqual(manifest["repository"], "https://github.com/nace-ai/drex-agent-skills")

    def test_cursor_manifest_ships_the_skills_and_nothing_claude_only(self):
        cursor = json.loads((ROOT / ".cursor-plugin/plugin.json").read_text())
        claude = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        for key in ("name", "version", "repository", "license"):
            self.assertEqual(cursor[key], claude[key], key)
        self.assertEqual(cursor["skills"], ["./skills/drex-for-harness/", "./skills/drexify/"])
        for path in cursor["skills"]:
            self.assertTrue((ROOT / path / "SKILL.md").is_file(), path)
        # Cursor discovers hooks/hooks.json and commands/ by default and expands ${CLAUDE_PLUGIN_ROOT}; the gates
        # read Claude-only settings, so the manifest names empty sets to replace that discovery (CON-542).
        self.assertEqual(cursor["hooks"], {"version": 1, "hooks": {}})
        self.assertEqual(cursor["commands"], [])
        self.assertNotIn("mcpServers", cursor)
        logo = ROOT / cursor["logo"]
        self.assertTrue(logo.is_file())
        width, height = struct.unpack(">II", logo.read_bytes()[16:24])  # PNG IHDR
        self.assertEqual(width, height)  # the Claude directory needs a square 512-2048 px PNG at assets/icon.png
        self.assertGreaterEqual(width, 512)
        self.assertEqual(cursor["logo"], "assets/icon.png")

    def test_github_urls_use_plural_repo(self):
        readme = (ROOT / "README.md").read_text()
        plugin = (ROOT / ".claude-plugin/plugin.json").read_text()
        for label, text in (("readme", readme), ("plugin.json", plugin)):
            urls = re.findall(r"https://github\.com/[^\s)\"']+", text)
            self.assertGreater(len(urls), 0, label)
            skill_urls = [url for url in urls if "drex-agent-skill" in url]
            self.assertGreater(len(skill_urls), 0, label)
            for url in skill_urls:
                self.assertIn("github.com/nace-ai/drex-agent-skills", url, f"{label}: {url}")
            bare = text.replace("nace-ai/drex-agent-skills", "")
            self.assertNotIn("nace-ai/drex-agent-skill", bare, label)

    def test_hook_context_names_both_skills(self):
        for value in ("true", "false", "bogus"):
            with self.subTest(value=value):
                context = self.context(value)
                self.assertIn("drex:drex-for-harness", context)
                self.assertIn("drex:drexify", context)

    def test_mcp_install_names_our_packages_never_npx_nace_mcp(self):
        skill = (ROOT / "skills" / "drex-for-harness" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`uvx nace-mcp` (PyPI) or `npx @nace-ai/mcp`", skill)
        self.assertIn("Never `npx nace-mcp`", skill)

    def test_two_automatic_skills_and_no_legacy_onboarding(self):
        skills = sorted((ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(skills, [ROOT / "skills/drex-for-harness/SKILL.md", ROOT / "skills/drexify/SKILL.md"])
        for path in skills:
            text = path.read_text()
            front = text.split("---\n", 2)[1]
            self.assertIn(f"name: {path.parent.name}\n", front)  # Agent Skills: name matches directory
            self.assertIn("license: MIT\n", front)
            self.assertIn("description: >\n", front)
            self.assertNotIn("disable-model-invocation: true", text)
        skill = skills[0].read_text()
        for path in skills:
            self.assertNotIn("${", path.read_text(), path.name)
        self.assertIn("## Find the useful workflow", skill)
        self.assertIn('"model": "drex-latest"', skill)
        self.assertIn("A request over the limit is refused with `422`", skill)
        self.assertNotIn("8,192", skill)
        for rule in ("Send `DREX_API_KEY` only to `https://drex.nace.ai`", "Compare the response `model` with the pinned id",
                     "**A task is not a preference:**", "fails closed", "never the same result as a real rejection",
                     "is not a guardrail", "`console.nace.ai` serves the same API", "a shorter total budget wins"):
            self.assertIn(rule, skill)
        self.assertIn('models --no-input', skill)
        self.assertNotIn("Examples include `drex-v1.0`", skill)
        self.assertIn("## Design the questions", skill)
        self.assertIn("## Call Drex", skill)
        self.assertIn("`drexify`", skill)
        drexify = skills[1].read_text()
        for heading in ("## Use with drex-for-harness", "## The bundled script", "## Scan the repository",
                        "## What counts as one site", "## Pick the status", "## Report the summary",
                        "## Pace the work", "## Implement one site"):
            self.assertIn(heading, drexify)
        for phrase in ("**One site is one decision function:**", "Use the first status that is true. Use only these four.",
                       "scan --repo <root> --groups <N>", "check <report> --repo <root> --fix",
                       "Do not shorten with `...`", "Counts must match the list, including zeros.", "only sampled",
                       "cheaper, faster model", "If the scan prints one group", "plan mode",
                       "activities, not workflow code", "If the script is missing or cannot run",
                       "scan --repo <root> --groups <N> --group <K>", "pipe the complete final text, plan included, to `check -`"):
            self.assertIn(phrase, drexify)
        self.assertTrue((ROOT / "skills/drexify/scripts/drexify.py").is_file())
        self.assertNotIn("## Call Drex", drexify)  # API contract lives in drex-for-harness only
        self.assertIsNone(re.search(r"claude|user_config|plugin", drexify, re.I))  # agent-agnostic
        readme = (ROOT / "README.md").read_text()
        self.assertRegex(readme, r"\A# (?:\S+ )?Drex for coding agents\n")
        self.assertRegex(readme, r"(?m)^## (?:\S+ )?Skills$")
        self.assertIsNone(re.search(r"skills/drex(?![-\w])", readme))  # no old single-skill path
        self.assertIn("console.nace.ai/login", readme)
        self.assertIn("export DREX_API_KEY='paste-your-key-here'", readme)
        # One command adds the marketplace and installs (CON-554); the gate is one setting on it.
        self.assertIn("claude plugin install drex --marketplace nace-ai/drex-agent-skills --config make_default=true", readme)
        self.assertIn("claude plugin install drex --marketplace nace-ai/drex-agent-skills --config gate=true", readme)
        self.assertNotIn("claude plugin marketplace add", readme)
        self.assertIsNone(re.search(r"\$\d+\.\d", readme.split('<a id="command-gate"></a>', 1)[1].split('<a id="done-gate"></a>', 1)[0]))
        self.assertIn("Not logged in · Please run /login", readme)
        self.assertIn("~/.zshrc", readme)
        self.assertIn("https://learn.chatgpt.com/docs/build-skills", readme)
        clone = 'git clone --depth 1 https://github.com/nace-ai/drex-agent-skills.git "$HOME/drex-agent-skills"'
        local_agents = ("OpenCode", "Cursor", "GitHub Copilot", "Windsurf", "Cline", "OpenClaw", "DeepSeek Harness", "Other harness")
        native_agents = ("Claude Code", "Hermes Agent", "Codex", "Gemini CLI", "Pi")
        for agent in (*local_agents, *native_agents):
            section = readme.split(f"### {agent}\n", 1)[1].split("\n### ", 1)[0]
            if agent in local_agents:
                self.assertIn(clone, section, agent)
            else:
                self.assertNotIn(clone, section, agent)
            self.assertRegex(section, r"Restart .+ after installation to load Drex", agent)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.config/opencode/skills/drex-for-harness', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.config/opencode/skills/drexify', readme)
        self.assertIn("~/.config/opencode/AGENTS.md", readme)
        self.assertIn("hermes skills install nace-ai/drex-agent-skills/skills/drex-for-harness\n", readme)
        self.assertIn("hermes skills install nace-ai/drex-agent-skills/skills/drexify\n", readme)
        self.assertIn("env_passthrough:\n    - DREX_API_KEY", readme)
        self.assertIn("https://github.com/nace-ai/drex-agent-skills/tree/main/skills/drex-for-harness", readme)
        self.assertIn("https://github.com/nace-ai/drex-agent-skills/tree/main/skills/drexify", readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.cursor/skills/drex-for-harness', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.cursor/skills/drexify', readme)
        self.assertIn("gemini skills install https://github.com/nace-ai/drex-agent-skills.git --path skills/drex-for-harness\n", readme)
        self.assertIn("gemini skills install https://github.com/nace-ai/drex-agent-skills.git --path skills/drexify\n", readme)
        self.assertIn('copilot skill add "$HOME/drex-agent-skills/skills/drex-for-harness"', readme)
        self.assertIn('copilot skill add "$HOME/drex-agent-skills/skills/drexify"', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.codeium/windsurf/skills/drex-for-harness', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.codeium/windsurf/skills/drexify', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" ~/.cline/skills/drex-for-harness', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drexify" ~/.cline/skills/drexify', readme)
        self.assertIn('openclaw skills install "$HOME/drex-agent-skills/skills/drex-for-harness" --global', readme)
        self.assertIn('openclaw skills install "$HOME/drex-agent-skills/skills/drexify" --global', readme)
        self.assertIn("pi install git:github.com/nace-ai/drex-agent-skills", readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drex-for-harness" "${DSH_HOME:-$HOME/.dsh}/skills/drex-for-harness"', readme)
        self.assertIn('ln -s "$HOME/drex-agent-skills/skills/drexify" "${DSH_HOME:-$HOME/.dsh}/skills/drexify"', readme)
        self.assertNotIn('cp "$HOME/drex-agent-skills', readme)
        self.assertNotIn("## Roo Code", readme)
        # skills.sh ranks skills by installs through this one command (CON-542); no flags, so it takes both skills.
        self.assertEqual(re.findall(r"npx skills add[^\n`]*", readme), ["npx skills add nace-ai/drex-agent-skills"])
        self.assertLess(readme.index("npx skills add"), readme.index("### Claude Code\n"))
        self.assertRegex(readme, r"(?m)^## (?:\S+ )?Install Drex for your agent$")
        self.assertIn("### Other harness\n", readme)
        self.assertNotIn("## Restart your agent\n", readme)
        self.assertLess(readme.index("### DeepSeek Harness\n"), readme.index("### Other harness\n"))
        self.assertRegex(readme, r"(?m)^## (?:\S+ )?Self-hosted Drex$")
        self.assertIn("https://github.com/nace-ai/drex-decision-models#runners", readme)
        self.assertIn("curl http://127.0.0.1:8000/health", readme)
        self.assertLess(readme.index("### Other harness\n"), readme.index("Self-hosted Drex\n"))
        self.assertNotIn("--config make_default=false", readme)
        self.assertNotIn("python", readme.lower())
        # The slash commands are the gates' sign-in and count, and the skill scan; no setup command for the skills.
        self.assertEqual(set(re.findall(r"/drex:[\w-]+", readme)),
                         {"/drex:guard-login", "/drex:guard-wrong", "/drex:skill-scan"})
        self.assertEqual(sorted(p.name for p in (ROOT / "commands").iterdir()),
                         ["guard-login.md", "guard-wrong.md", "skill-scan.md"])
        self.assertNotIn("/reload-plugins", readme)
        self.assertNotIn("drex-default", readme + skill)
        self.assertIsNone(re.search(r"jev|typesafe", readme + skill, re.I))

    def test_skill_example_report_passes_check(self):
        skill = (ROOT / "skills" / "drexify" / "SKILL.md").read_text(encoding="utf-8")
        example = skill.split("```text\n", 1)[1].split("```", 1)[0]
        pointers = re.findall(r"`([\w/]+\.py):(\d+)`", example)
        self.assertGreaterEqual(len(pointers), 5)
        with tempfile.TemporaryDirectory() as folder:
            for rel, line in pointers:
                path = Path(folder) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                body = ["# filler"] * (int(line) - 1) + ["def decide(text):", "    return text", ""]
                path.write_text("\n".join(body), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "skills" / "drexify" / "scripts" / "drexify.py"),
                 "check", "-", "--repo", folder],
                input=example, capture_output=True, text=True, timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "ok")


if __name__ == "__main__":
    unittest.main()
