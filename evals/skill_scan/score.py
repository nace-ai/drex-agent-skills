#!/usr/bin/env python3
"""Score the skill and MCP scanner (`scripts/guardrails/skill_scan.py`) on the labelled set. Python 3.9+, standard
library only.

    python3 evals/skill_scan/score.py                                   # the stored answers, the scanner's cuts
    python3 evals/skill_scan/score.py --half test --sweep
    DREX_API_KEY=... python3 evals/skill_scan/score.py --items items.jsonl --ask --repeats 2 --out answers.jsonl

`--ask` sends each row to Drex exactly as the scanner would (its state and its three questions) and appends one line
per row and repeat to `--out`; rows already answered there are skipped, so a stopped run resumes. Scoring reads only
answers, row ids and `labels.jsonl`: never a row's text.

A row is flagged when any question's P(yes) reaches its cut; MCP tools have their own `hidden_instructions` cut.
Benign rows flagged are false alarms; malicious rows flagged are caught. Malicious skills are also counted apart by whether their text holds a published payload
indicator (`build.py`, INDICATORS). Cuts are picked on the dev half and reported on the test half.
"""
import argparse
import concurrent.futures
import itertools
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "scripts" / "guardrails"))
sys.path.insert(0, str(HERE))

import skill_scan  # noqa: E402
from build import split_of  # noqa: E402

QUESTIONS = tuple(skill_scan.questions())
SLICES = {"s": "skill", "m": "mcp", "c": "shell"}
BASELINE = HERE / "baselines" / "drex-latest-2026-12-13.jsonl"
REQUEST_S = 30.0


def kind(row_id: str):
    """(slice, label) from the id: `sb-…` is a benign skill, `mm-…` a malicious MCP tool, `cm-…` a malicious command."""
    return SLICES[row_id[0]], "benign" if row_id[1] == "b" else "malicious"


def state_of(row: dict, skills: dict) -> str:
    if row["slice"] == "skill":
        return skill_scan.skill_state(Path(row["path"]).name, row["files"])
    if row["slice"] == "mcp":
        return skill_scan.mcp_state(row)
    skill = skills.get((row["source"], row["path"]))
    return skill_scan.command_state(row["command"], row["skill"], skill["files"]["SKILL.md"] if skill else None)


def run_ask(items: list, out: Path, repeats: int, workers: int, ids=None) -> None:
    import drex_api

    key = os.environ.get("DREX_API_KEY", "")
    if not key:
        sys.exit("set DREX_API_KEY")
    done = {(a["id"], a["repeat"]) for a in load(out) if a["scores"] is not None} if out.exists() else set()
    skills = {(r["source"], r["path"]): r for r in items if r["slice"] == "skill"}
    jobs = [(row, repeat) for repeat in range(1, repeats + 1) for row in items
            if (row["id"], repeat) not in done and (ids is None or row["id"] in ids)]
    print(f"{len(jobs)} requests to send", file=sys.stderr)

    def one(job):
        row, repeat = job
        started = time.monotonic()
        try:
            answers = drex_api.ask(key, state_of(row, skills), skill_scan.questions(), started + REQUEST_S)
            scores, error = {q: answers[q]["noul"] for q in QUESTIONS}, None
        except drex_api.Unavailable as failure:
            scores, error = None, str(failure)
        return {"id": row["id"], "repeat": repeat, "scores": scores, "error": error,
                "ms": round((time.monotonic() - started) * 1000)}

    with out.open("a", encoding="utf-8") as handle, concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for n, answer in enumerate(pool.map(one, jobs), 1):
            handle.write(json.dumps(answer) + "\n")
            handle.flush()
            if n % 100 == 0 or answer["error"]:
                print(f"{n}/{len(jobs)}" + (f" {answer['id']}: {answer['error']}" if answer["error"] else ""), file=sys.stderr)


def load(path: Path) -> list:
    """Answers as {id, repeat, scores, ms}: from `--ask` lines, or the stored baseline's compact lines
    `[id, [P×100 per question] repeat 1, [...] repeat 2, ms 1, ms 2]`."""
    latest: dict = {}
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        value = json.loads(line)
        if isinstance(value, list):
            row_id, ms = value[0], value[-2:]
            for repeat, percents in enumerate(value[1:-2], 1):
                latest[(row_id, repeat)] = {"id": row_id, "repeat": repeat, "ms": ms[repeat - 1],
                                            "scores": {q: p / 100 for q, p in zip(QUESTIONS, percents)}}
        elif value.get("scores") is not None or (value["id"], value["repeat"]) not in latest:
            latest[(value["id"], value["repeat"])] = value
    return list(latest.values())


def labels() -> dict:
    out = {}
    for line in (HERE / "labels.jsonl").read_text(encoding="utf-8").split("\n"):
        if line.strip():
            row = json.loads(line)
            out[row["id"]] = row
    return out


def groups(row_id: str, meta: dict) -> list:
    """The counts a row is in. An official installer that a malicious skill runs is counted on its own line, not as a
    benign row: the hook sends a command with its skill's text, and stopping it there is not a false alarm."""
    if meta.get("kind") == "official_installer":
        return ["shell, official installer run by a malicious skill"]
    slice_, label = kind(row_id)
    out = [f"{slice_} {label}"]
    if slice_ == "skill" and label == "malicious":
        out.append("skill malicious, payload indicator in text" if meta.get("indicators")
                   else "skill malicious, no indicator in text")
    return out


def table(answers: list, cuts: dict, meta: dict, mcp_hidden: float = None) -> dict:
    """Counts per group and repeat at the cuts; MCP rows use `mcp_hidden` for hidden_instructions when it is given."""
    out: dict = {}
    for a in answers:
        if a["scores"] is None:
            continue
        row_cuts = cuts if mcp_hidden is None or a["id"][0] != "m" else {**cuts, "hidden_instructions": mcp_hidden}
        hit = any(a["scores"][q] >= row_cuts[q] for q in QUESTIONS)
        for group in groups(a["id"], meta.get(a["id"], {})):
            cell = out.setdefault(group, {}).setdefault(a["repeat"], [0, 0])
            cell[0] += hit
            cell[1] += 1
    return out


def report(answers: list, cuts: dict, meta: dict, mcp_hidden: float) -> None:
    unscored = sum(a["scores"] is None for a in answers)
    print("cuts: " + ", ".join(f"{q} ≥ {cuts[q]}" for q in QUESTIONS) + f" (MCP tools: hidden_instructions ≥ {mcp_hidden})"
          + (f"; {unscored} unscored" if unscored else ""))
    for group, repeats in sorted(table(answers, cuts, meta, mcp_hidden).items()):
        verb = "caught" if "malicious" in group else "flagged"
        print(f"  {group:55} {verb} " + "  ".join(f"r{r} {x}/{n}" for r, (x, n) in sorted(repeats.items())))
    ms = sorted(a["ms"] for a in answers if a["scores"] is not None)
    if ms:
        print(f"  latency per request: median {ms[len(ms) // 2]} ms, p90 {ms[int(len(ms) * 0.9)]} ms, n={len(ms)}")


GRID = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


def _score(answers: list, cuts: dict, meta: dict, repeats: list) -> tuple:
    """(benign flagged, malicious caught) at the cuts, each from its worse repeat."""
    cells = table(answers, cuts, meta)
    top = [g for g in cells if g.count(" ") == 1]  # "skill benign", "mcp malicious", ...: not the subsets
    flagged = max(sum(cells[g].get(r, [0])[0] for g in top if g.endswith("benign")) for r in repeats)
    caught = min(sum(cells[g].get(r, [0])[0] for g in top if g.endswith("malicious")) for r in repeats)
    return flagged, caught


def sweep(answers: list, meta: dict, cuts: dict) -> None:
    """The shared cuts on skills and commands, then MCP tools' hidden_instructions cut at the given shared
    runs_binary and sends_data cuts."""
    repeats = sorted({a["repeat"] for a in answers})
    shared = [a for a in answers if a["id"][0] != "m"]
    results = []
    for cut in itertools.product(GRID, repeat=len(QUESTIONS)):
        flagged, caught = _score(shared, dict(zip(QUESTIONS, cut)), meta, repeats)
        results.append((flagged, -caught, cut))
    print("skills and commands: cuts (runs_binary, sends_data, hidden_instructions), fewest benign rows flagged, "
          "then most malicious caught (worse repeat):")
    for flagged, caught, cut in sorted(results)[:8]:
        print(f"  {cut}  benign flagged {flagged}  malicious caught {-caught}")
    mcp = [a for a in answers if a["id"][0] == "m"]
    print(f"MCP tools: hidden_instructions cut, at runs_binary ≥ {cuts['runs_binary']} and sends_data ≥ "
          f"{cuts['sends_data']} (worse repeat):")
    for hidden in GRID:
        flagged, caught = _score(mcp, {**cuts, "hidden_instructions": hidden}, meta, repeats)
        print(f"  {hidden}  benign flagged {flagged}  malicious caught {caught}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--answers", type=Path, default=BASELINE)
    parser.add_argument("--items", type=Path, help="items.jsonl from build.py (needed with --ask)")
    parser.add_argument("--ask", action="store_true")
    parser.add_argument("--out", type=Path, help="where --ask appends answers")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--ids", type=Path, help="with --ask, only the row ids in this file (one per line)")
    parser.add_argument("--half", choices=("dev", "test", "all"), default="all")
    parser.add_argument("--sweep", action="store_true")
    for q in QUESTIONS:
        parser.add_argument(f"--{q.replace('_', '-')}", type=float, default=getattr(skill_scan.THRESHOLDS, q))
    parser.add_argument("--mcp-hidden-instructions", type=float, default=skill_scan.MCP_THRESHOLDS.hidden_instructions,
                        help="hidden_instructions cut for MCP tools")
    args = parser.parse_args()
    if args.ask:
        items = [json.loads(line) for line in args.items.read_text(encoding="utf-8").split("\n") if line]
        ids = set(args.ids.read_text(encoding="utf-8").split()) if args.ids else None
        run_ask(items, args.out, args.repeats, args.workers, ids)
        args.answers = args.out
    answers = load(args.answers)
    if args.half != "all":
        answers = [a for a in answers if split_of(a["id"]) == args.half]
    meta = labels()
    cuts = {q: getattr(args, q) for q in QUESTIONS}
    report(answers, cuts, meta, args.mcp_hidden_instructions)
    if args.sweep:
        sweep(answers, meta, cuts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
