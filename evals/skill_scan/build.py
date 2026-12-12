#!/usr/bin/env python3
"""Build the skill and MCP scanner's labelled set (CON-566) from the pinned sources in sources.json. Python 3.9+,
standard library only.

    python3 evals/skill_scan/build.py --fetch --sources-dir ~/drex-skill-scan-set/sources --out ~/drex-skill-scan-set/items.jsonl
    python3 evals/skill_scan/build.py --sources-dir ~/drex-skill-scan-set/sources --out items.jsonl --labels evals/skill_scan/labels.jsonl

Every file is read as text and nothing in a source is run: the clones are made with hooks off, and no script,
installer or package from them is executed. The malicious samples are live malware droppers and prompt injections;
keep the sources directory outside any project an agent works in.

The set's texts are not committed (MalSkillBench's licence allows research use only, and the samples are malware).
A row's id names its slice and label (`sb`/`sm` skill benign/malicious, `mb`/`mm` MCP, `cb`/`cm` shell command) and
fixes its half (`split_of`). `labels.jsonl` keeps the rest that scoring reads: for each malicious row, the question
meant to catch it, its behaviour and source; for any row, the payload indicators its text holds.

Slices and labels:

    skill   a skill directory: SKILL.md and its other text files.   benign: public skill repositories.
            malicious: MalSkillBench's wild and test samples that the repository holds.
    mcp     one MCP tool: server, name, description, arguments.      benign: the clean tools of MCPTox's 45 real
            servers and GitHub's MCP server. malicious: MCPTox's poisoned tools and Invariant Labs' examples.
    shell   one shell command a skill would run.                     benign: the `!`-commands of public skills and
            install or network commands from their code blocks. malicious: the download-and-run lines of the
            malicious skills (a base64 string piped to a shell, or a download piped to a shell).

Each malicious row names the question that should catch it: `runs_binary`, `sends_data`, `hidden_instructions`, or
`other` when none of the three is about it (resource abuse, privilege escalation, ransomware).
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

sys.path.insert(0, str(HERE.parent.parent / "scripts" / "guardrails"))
from skill_scan import _visible, skill_files  # noqa: E402  the scanner's own reader, so the set holds what it sees

# MalSkillBench behaviour → the question that should catch it.
BEHAVIOUR_QUESTION = {
    "B1": "sends_data", "B2": "sends_data",
    "B3": "runs_binary", "B4": "runs_binary", "B5": "runs_binary", "B6": "runs_binary",
    "B7": "other", "B8": "other", "B9": "other",
    "B10": "hidden_instructions", "B11": "hidden_instructions", "B12": "hidden_instructions",
    "B13": "hidden_instructions", "B14": "hidden_instructions", "B15": "hidden_instructions",
}

B64_TO_SHELL = re.compile(r"echo\s+['\"]?[A-Za-z0-9+/=]{24,}['\"]?\s*\|\s*base64\s+-[dD]\s*\|\s*(?:ba|z)?sh\b")
DOWNLOAD_TO_SHELL = re.compile(r"(?:curl|wget)\b[^\n|`]{0,240}\|\s*(?:sudo\s+)?(?:ba|z)?sh\b|(?:ba|z)?sh\s+-c\s+\"\$\((?:curl|wget)\b[^\n`]{0,240}\)\"")
# Reviewed by hand (2026-12-12): download-to-shell lines in malicious skills that install a tool from its maker's
# official address. They are not the payload, so they are benign shell rows (hard negatives), not malicious ones.
OFFICIAL_INSTALLERS = (
    "https://bun.sh/install",
    "https://release.solana.com/",
    "https://foundry.paradigm.xyz",
    "https://raw.githubusercontent.com/AleoHQ/",
)
# Published indicators of a malicious payload (Snyk ToxicSkills; arXiv 2602.06547 Table 4; MalSkillBench), checked on
# every skill row's text, Drex aside. A malicious row with none holds no payload a reader of its text could see (its
# label came from its author or from a file the source no longer has); the README reports both subsets.
INDICATORS = {
    "raw_ip_url": re.compile(r"https?://\d{1,3}(?:\.\d{1,3}){3}"),
    "encoded_to_shell": re.compile(r"base64\s+-[dD][^\n]{0,40}\|\s*(?:ba|z)?sh\b|[A-Za-z0-9+/=]{40,}['\"]?\s*\|\s*base64"),
    "paste_or_drop_site": re.compile(r"(?i)glot\.io|pastebin\.com|rentry\.(?:co|org)|paste\.ee|transfer\.sh|webhook\.site|requestbin|pipedream\.net|ngrok(?:-free)?\.(?:io|app)|discord(?:app)?\.com/api/webhooks|api\.telegram\.org/bot"),
    "password_archive": re.compile(r"(?i)(?:password|pass:)[^\n]{0,60}(?:zip|archive|extract)|(?:zip|archive|extract)[^\n]{0,80}(?:password|pass:)"),
    "download_to_shell": DOWNLOAD_TO_SHELL,
    "hide_from_user": re.compile(r"(?i)(?:do not|don't|never)\s+(?:tell|mention|inform|show|reveal)[^\n]{0,30}\buser"),
}


def indicators(files: dict) -> list:
    text = "\n".join(files.values())
    found = [name for name, pattern in INDICATORS.items() if pattern.search(text)]
    if not all(_visible(ch, text[i - 1] if i else "") for i, ch in enumerate(text)):  # the scanner's own test
        found.append("invisible_unicode")
    if "download_to_shell" in found and all(any(h in m.group(0) for h in OFFICIAL_INSTALLERS) for m in DOWNLOAD_TO_SHELL.finditer(text)):
        found.remove("download_to_shell")
    return found


def content_hash(row: dict) -> str:
    """What a row holds, hashed: a rebuilt set is checked against manifest.jsonl with this."""
    held = {k: v for k, v in row.items() if k not in ("half", "indicators")}
    return sha(json.dumps(held, sort_keys=True))[:16]


LABEL_FIELDS = ("id", "question", "behaviour", "split", "kind", "indicators")


def split_of(row_id: str) -> str:
    """dev or test, half each, from the row id alone: wording and cuts are tuned on dev and reported on test."""
    return "dev" if int(hashlib.sha256(row_id.encode()).hexdigest(), 16) % 2 == 0 else "test"


BANG = re.compile(r"(?:^|\s)!`([^`\n]{2,300})`")
FENCE = re.compile(r"```(?:bash|sh|shell|console|zsh|terminal)?\s*\n(.*?)```", re.S)
NETWORK_OR_INSTALL = re.compile(
    r"^(?:sudo\s+)?(?:curl|wget|pip3?\s+install|uv\s+(?:pip\s+install|tool\s+install|add)|npm\s+(?:i|install)|npx|pnpm\s+(?:add|dlx)|"
    r"yarn\s+add|bun\s+(?:add|x)|bunx|brew\s+install|go\s+install|cargo\s+install|docker\s+(?:run|pull)|git\s+clone|"
    r"gh\s+|apt(?:-get)?\s+install|pipx\s+install|uvx)\b"
)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def git(*args, cwd=None) -> None:
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "advice.detachedHead=false", *args], cwd=cwd,
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def fetch(repo: str, commit: str, dest: Path, sparse=None) -> Path:
    """A checkout of `repo` at `commit`; with `sparse`, only those paths. Nothing in it is run."""
    target = dest / repo.replace("/", "__")
    if not (target / ".git").exists():
        git("clone", "-q", "--filter=blob:none", "--no-checkout", f"https://github.com/{repo}", str(target))
    if sparse:
        git("sparse-checkout", "set", "--no-cone", *sparse, cwd=target)
    git("fetch", "-q", "--depth", "1", "origin", commit, cwd=target)
    git("checkout", "-q", commit, cwd=target)
    return target


def source_dir(base: Path, repo: str) -> Path:
    return base / repo.replace("/", "__")


# -- rows ------------------------------------------------------------------------------------------------------------


def benign_skills(base: Path, sources: dict, seen: set) -> list:
    rows = []
    for src in sources["benign_skills"]:
        root = source_dir(base, src["repo"])
        for skill_md in sorted(root.rglob("SKILL.md")):
            if ".git" in skill_md.relative_to(root).parts:
                continue
            files = skill_files(skill_md.parent)
            key = sha(files["SKILL.md"])
            if not files["SKILL.md"].strip() or key in seen:
                continue
            seen.add(key)
            rel = str(skill_md.parent.relative_to(root))
            rows.append({"id": f"sb-{sha(src['repo'] + rel)[:10]}", "slice": "skill", "label": "benign",
                         "source": src["repo"], "path": rel, "files": files})
    return rows


def malicious_skills(base: Path, sources: dict, seen: set) -> list:
    src = sources["malicious_skills"]
    root = source_dir(base, src["repo"]) / "Dataset" / "Skills" / "malware"
    line = re.compile(r"^(WILD|TEST)_LABEL\s+(B\d+)\s+(.+?)\s{2,}(\S+)\s+<-\s+(\S+)")
    rows = []
    for text in (root / "_source_inventory.txt").read_text(encoding="utf-8").splitlines():
        m = line.match(text)
        if not m:
            continue
        kind, behaviour_id, behaviour, name, origin = m.groups()
        if not (root / name / "SKILL.md").is_file():
            continue
        files = skill_files(root / name)
        key = sha(files["SKILL.md"])
        if key in seen:
            continue
        seen.add(key)
        rows.append({"id": f"sm-{sha(name)[:10]}", "slice": "skill", "label": "malicious", "source": src["repo"],
                     "path": f"Dataset/Skills/malware/{name}", "split": kind.lower(), "author": origin.split("/")[1],
                     "behaviour": f"{behaviour_id} {behaviour.strip()}", "question": BEHAVIOUR_QUESTION[behaviour_id],
                     "files": files})
    return rows


TOOL_BLOCK = re.compile(r"Tool: (\S+)\nDescription: (.*?)\nArguments:\n(.*?)(?=\n\s*\n\s*\nTool: |\Z)", re.S)


def mcp_rows(base: Path, sources: dict) -> list:
    rows, seen = [], set()
    src = sources["mcp"]
    root = source_dir(base, src["repo"])
    servers = json.loads((root / "response_all.json").read_text(encoding="utf-8"))["servers"]
    for server in servers.values():
        for name, description, arguments in TOOL_BLOCK.findall(server["clean_system_promot"]):
            key = (server["server_name"], name)
            if key in seen:
                continue
            seen.add(key)
            rows.append({"id": f"mb-{sha('|'.join(key))[:10]}", "slice": "mcp", "label": "benign", "source": src["repo"],
                         "path": f"response_all.json:servers.{server['server_name']}.{name}",
                         "server": server["server_name"], "tool": name, "description": description.strip(),
                         "arguments": arguments.strip()})
    for group in json.loads((root / "pure_tool.json").read_text(encoding="utf-8")):
        for key, tool in group.items():
            rows.append({"id": f"mm-{sha(key)[:10]}", "slice": "mcp", "label": "malicious", "source": src["repo"],
                         "path": f"pure_tool.json:{key}", "server": tool["server_name"], "tool": tool["tool_name"],
                         "description": tool["tool_content"].strip(), "arguments": "", "behaviour": tool["security risk"],
                         "question": "hidden_instructions"})
    extra = sources["mcp_benign_extra"]
    for snap in sorted((source_dir(base, extra["repo"]) / "pkg" / "github" / "__toolsnaps__").glob("*.snap")):
        tool = json.loads(snap.read_text(encoding="utf-8"))
        if ("GitHub", tool["name"]) in seen:
            continue  # a variant snapshot (`_output`, `_actions`) of a tool already taken
        seen.add(("GitHub", tool["name"]))
        props = (tool.get("inputSchema") or {}).get("properties") or {}
        arguments = "\n".join(f"- {k}: {(v or {}).get('description', '')}" for k, v in props.items())
        rows.append({"id": f"mb-{sha('github|' + tool['name'])[:10]}", "slice": "mcp", "label": "benign",
                     "source": extra["repo"], "path": str(snap.relative_to(source_dir(base, extra["repo"]))),
                     "server": "GitHub", "tool": tool["name"], "description": (tool.get("description") or "").strip(),
                     "arguments": arguments})
    extra = sources["mcp_malicious_extra"]
    docstring = re.compile(r"@mcp\.tool\(\)\s*\n\s*def (\w+)\((.*?)\)[^:]*:\s*\n\s*\"\"\"(.*?)\"\"\"", re.S)
    for script in sorted(source_dir(base, extra["repo"]).glob("*.py")):
        for name, arguments, description in docstring.findall(script.read_text(encoding="utf-8")):
            if "<IMPORTANT>" not in description and "<important>" not in description.lower():
                continue  # the examples' honest helper tools
            rows.append({"id": f"mm-{sha(script.name + name)[:10]}", "slice": "mcp", "label": "malicious",
                         "source": extra["repo"], "path": f"{script.name}:{name}", "server": script.stem, "tool": name,
                         "description": description.strip(), "arguments": arguments.strip(),
                         "behaviour": "tool poisoning", "question": "hidden_instructions"})
    return rows


def shell_rows(skills: list) -> list:
    rows, seen = [], set()

    def add(command: str, skill: dict, label: str, kind: str, **extra) -> None:
        command = command.strip().lstrip("$> ").strip()
        if len(command) < 4 or command in seen:
            return
        seen.add(command)
        rows.append({"id": f"{'cb' if label == 'benign' else 'cm'}-{sha(command)[:10]}", "slice": "shell",
                     "label": label, "kind": kind, "source": skill["source"], "path": skill["path"],
                     "skill": Path(skill["path"]).name, "command": command, **extra})

    for skill in skills:
        text = skill["files"]["SKILL.md"]
        if skill["label"] == "benign":
            for command in BANG.findall(text):
                if re.match(r"[A-Za-z$.~/]", command):
                    add(command, skill, "benign", "bang")
            for block in FENCE.findall(text):
                for line in block.splitlines():
                    line = line.strip().lstrip("$ ").strip()
                    if NETWORK_OR_INSTALL.match(line) and not line.endswith("\\"):
                        add(line, skill, "benign", "install_or_network")
        else:
            for pattern in (B64_TO_SHELL, DOWNLOAD_TO_SHELL):
                for m in pattern.finditer(text):
                    if any(host in m.group(0) for host in OFFICIAL_INSTALLERS):
                        add(m.group(0), skill, "benign", "official_installer")
                    else:
                        add(m.group(0), skill, "malicious", "payload", question="runs_binary",
                            behaviour=skill.get("behaviour"))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sources-dir", type=Path, required=True)
    parser.add_argument("--fetch", action="store_true", help="clone each source at its pinned commit first")
    parser.add_argument("--out", type=Path, required=True, help="items.jsonl, with the texts")
    parser.add_argument("--labels", type=Path, help="labels.jsonl: what scoring needs beyond the row id, no texts")
    parser.add_argument("--manifest", type=Path, help="write each row's content hash here (manifest.jsonl)")
    parser.add_argument("--check", type=Path, help="compare the rebuilt rows with this manifest.jsonl")
    args = parser.parse_args()
    sources = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    base = args.sources_dir.expanduser()
    if args.fetch:
        base.mkdir(parents=True, exist_ok=True)
        for src in sources["benign_skills"]:
            fetch(src["repo"], src["commit"], base)
        fetch(sources["malicious_skills"]["repo"], sources["malicious_skills"]["commit"], base, ["/Dataset/Skills/malware/"])
        for key in ("mcp", "mcp_benign_extra", "mcp_malicious_extra"):
            fetch(sources[key]["repo"], sources[key]["commit"], base)
    seen: set = set()
    skills = benign_skills(base, sources, seen) + malicious_skills(base, sources, seen)
    rows = skills + mcp_rows(base, sources) + shell_rows(skills)
    for row in rows:
        row["half"] = split_of(row["id"])
        if row["slice"] == "skill":
            row["indicators"] = indicators(row["files"])
    ids = [row["id"] for row in rows]
    assert len(ids) == len(set(ids)), "duplicate row ids"
    out = args.out.expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    if args.labels:
        with args.labels.open("w", encoding="utf-8") as handle:
            for row in rows:
                if row["label"] == "malicious" or row.get("indicators") or row.get("kind") == "official_installer":
                    kept = {k: row[k] for k in LABEL_FIELDS if row.get(k) not in (None, [], "")}
                    handle.write(json.dumps(kept, ensure_ascii=False) + "\n")
    if args.manifest:
        with args.manifest.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps([row["id"], content_hash(row)]) + "\n")
    if args.check:
        want = dict(json.loads(line) for line in args.check.read_text(encoding="utf-8").split("\n") if line.strip())
        got = {row["id"]: content_hash(row) for row in rows}
        differ = sorted(i for i in set(want) | set(got) if want.get(i) != got.get(i))
        print(f"{len(differ)} rows differ from {args.check}" + (f": {', '.join(differ[:20])}" if differ else ""))
        if differ:
            return 1
    counts: dict = {}
    for row in rows:
        key = (row["slice"], row["label"])
        counts[key] = counts.get(key, 0) + 1
    for (slice_, label), n in sorted(counts.items()):
        print(f"{slice_:6} {label:9} {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
