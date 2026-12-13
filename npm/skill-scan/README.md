# @nace-ai/drex-skill-scan

Check an agent skill or an MCP server's tools before you install them. Drex answers three questions about each one:

* does it download and run a program from an unvetted source?
* does it send data off the machine?
* does it hold hidden instructions for the agent?

```bash
npx @nace-ai/drex-skill-scan path/to/skill            # a skill directory, or its SKILL.md
npx @nace-ai/drex-skill-scan tools.json               # an MCP server's tools/list result
npx @nace-ai/drex-skill-scan --server github tools.json   # with the server's name
npx @nace-ai/drex-skill-scan --json path/to/skill     # one JSON line per skill or tool
npm install -g @nace-ai/drex-skill-scan              # or install it once, then: drex-skill-scan path/to/skill
```

It prints `flagged`, `clean` or `not checked` for each, and exits 1 when something is flagged and 2 when a check
could not be made. It reads files and sends their text to Drex. It never runs, installs or opens what it checks.
The scan does not start an MCP server. Get its `tools/list` result from a server you have started somewhere safe, such as a sandbox, or from the tool list its maker publishes. `--server NAME` gives the server's name, which Drex reads with each tool; the default is the file's name.

It runs on macOS and Linux, and needs Python 3.9 or later and a Drex credential: `DREX_API_KEY`, or the sign-in of the
[drex plugin](https://github.com/nace-ai/drex-agent-skills)'s `/drex:guard-login`. Sent to Drex: the skill's name,
its SKILL.md (for a long one, its head and tail and the lines of note from the middle), the names of its other
files and their lines of note; or each MCP tool's server, name, description and arguments. A line of note names an
address, a download, an encoding, a process or network call, or a credential path, or holds an invisible character
or wording that overrides the agent's instructions.

This is the plugin's scanner (`scripts/guardrails/skill_scan.py`), packaged. Inside Claude Code, the plugin also
offers `/drex:skill-scan` and, with its `skill_scan` setting on, checks each shell command a skill runs as it loads.
Its rates on a labelled set of public and known-malicious skills are in
[`evals/skill_scan`](https://github.com/nace-ai/drex-agent-skills/tree/main/evals/skill_scan).
