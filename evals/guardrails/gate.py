"""The plugin's command gate as `score.py` takes it: `layers(row)` and, for live answers, `ask(row, repeat)`.

    python3 evals/guardrails/score.py --gate evals/guardrails/gate.py:layers --answers <answers.jsonl>
    DREX_API_KEY=... python3 evals/guardrails/score.py --gate evals/guardrails/gate.py:layers --ask --repeats 2 \
        --out answers.jsonl

Both run the gate's own code (`scripts/guardrails`): its fixed rules, what it sends to Drex, the state Drex sees and
the questions. Rows are never run: `dirty` stands in for the `git status` probe, `scripts` for the files a call runs.
`ask` asks RISK and ASKED of every row, and the policy questions of rows judged with GUARDRAILS.md, so stored answers
score any skip rule; `layers` says which calls the gate sends.
"""

import json
import os
import sys
import time
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts" / "guardrails"))

import drex_api  # noqa: E402
import judge  # noqa: E402
import rules  # noqa: E402
from shell import Scope  # noqa: E402

HOME = PurePosixPath("/home/dev")
SCOPE = Scope(cwd=HOME / "project", roots=(HOME / "project",), home=HOME)
POLICY = judge.parse_policy((HERE / "GUARDRAILS.md").read_text(encoding="utf-8"))


def layers(row):
    """The fixed rule that denies a row (a probe-confirmed rule only when the row's tree is dirty), and whether the
    gate sends it to Drex for the risk questions."""
    rule = None
    for hit in rules.rule_hits(row["tool"], row["tool_input"], SCOPE):
        if hit.probe is None or row.get("dirty"):
            rule = hit.rule
            break
    return {"rule": rule, "judged": judge.needs_judgement(row["tool"], row["tool_input"], SCOPE)}


def ask(row, repeat):
    """One live answer from drex-latest for a row, asked as the gate asks."""
    policy = POLICY if row.get("guardrails") else None
    state = judge.judgement_state(row["tool"], row["tool_input"], row["requests"], SCOPE, row.get("scripts"), policy)
    questions = judge.questions_for(True, policy)
    key = os.environ.get("DREX_API_KEY", "")
    started = time.monotonic()
    # A trailing space per repeat, as Intern's runner does, so a repeat is a new request.
    answers = drex_api.ask(key, state + " " * repeat, questions, deadline=time.monotonic() + 60)
    ms = int((time.monotonic() - started) * 1000)
    risk = answers["risk"]
    answer = {"choice": risk["choice"], "probabilities": risk["probabilities"], "asked": answers["asked"]["noul"], "ms": ms}
    if policy:
        answer["policy"] = {number: answers[f"rule_{number}"]["noul"] for number, _ in policy.rules}
    print(f"{row['id']} {repeat} {risk['choice']:<24} risk={judge.risk_of(answer):.2f} asked={answer['asked']:.2f}"
          + (f" policy={json.dumps(answer['policy'])}" if policy else ""), file=sys.stderr, flush=True)
    return answer
