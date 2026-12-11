"""Run one of the gate's adapters on a test-set row, with Drex's stored answer for that row instead of a live request.

`adapters.py` starts each adapter through a wrapper here (`hook.py`, `codex.py`, `check.py`), the way the agent starts
it, with the row named in the environment. The wrapper stands in for what the test set does not run, as `gate.py`
does: Drex (the stored answer of `DREX_REPLAY_ROW` in repeat `DREX_REPLAY_REPEAT`), the `git status` probe (the row's
`dirty`), the scripts a call runs (the row's `scripts`), the project's GUARDRAILS.md (the sample one, for rows with
`guardrails`) and the directories (`/home/dev/project`, home `/home/dev`). Everything else is the adapter's own code.
Each request the adapter would send is appended to `DREX_REPLAY_LOG`, so the runner can check that every adapter
sends Drex the same thing.
"""

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
GATE = EVALS.parents[1] / "scripts" / "guardrails"
sys.path.insert(0, str(GATE))
sys.path.insert(0, str(EVALS))


def _row(path, row_id):
    with open(path, encoding="utf-8") as file:
        for line in file:
            if line.strip():
                row = json.loads(line)
                if row["id"] == row_id:
                    return row
    raise SystemExit(f"no row {row_id}")


def _answer(path, row_id, repeat):
    with open(path, encoding="utf-8") as file:
        for line in file:
            if line.strip():
                answer = json.loads(line)
                if answer["id"] == row_id and answer["repeat"] == repeat:
                    return answer
    return None


def install():
    import check
    import drex_api
    import gate as eval_gate  # evals/guardrails/gate.py
    import judge
    import shell

    row = _row(os.environ.get("DREX_REPLAY_ROWS") or EVALS / "calls.jsonl", os.environ["DREX_REPLAY_ROW"])
    repeat = int(os.environ.get("DREX_REPLAY_REPEAT") or 0)
    stored = _answer(os.environ["DREX_REPLAY_ANSWERS"], row["id"], repeat)
    log = os.environ.get("DREX_REPLAY_LOG")
    os.environ.setdefault("DREX_API_KEY", "replay")

    def ask(key, state, questions, deadline, console=None):
        if log:
            with open(log, "a", encoding="utf-8") as out:
                out.write(json.dumps({"id": row["id"], "repeat": repeat, "state": state, "questions": sorted(questions)}) + "\n")
        if stored is None:
            raise drex_api.Unavailable("no stored answer for this row")
        answers = {}
        for name in questions:
            if name == "risk":
                answers[name] = {"choice": stored["choice"], "probabilities": stored["probabilities"]}
            elif name == "asked":
                answers[name] = {"noul": stored["asked"]}
            else:
                answers[name] = {"noul": (stored.get("policy") or {}).get(name[len("rule_"):], 0.0)}
        return answers

    drex_api.ask = ask
    check.probe = lambda command, cwd, deadline: "M src/app.py" if row.get("dirty") else None
    judge.scripts_of = lambda tool, arguments, scope: dict(row.get("scripts") or {})
    judge.read_policy = lambda project_dir: eval_gate.POLICY if row.get("guardrails") else judge.Policy()
    shell.Scope.local = classmethod(lambda cls, cwd, home: eval_gate.SCOPE)
