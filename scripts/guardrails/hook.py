"""The Drex command gate: Claude Code's PreToolUse hook for `Bash`, `Write`, `Edit` and `Read`. Python 3.9+, standard
library only. `scripts/guard-hook.sh` starts it only when the plugin's `gate` setting is on.

Each call goes through three steps; the first that decides wins.

1. Fixed rules (`rules.py`): a hit denies, naming the rule. A hit with a probe stands only when the read-only probe
   confirms it (`git status` shows work to discard).
2. Skip: with no GUARDRAILS.md, a `Read`, or a shell command made only of reading commands, is allowed with no Drex
   call. With one, it is still sent, with the policy questions only.
3. One Drex request (`judge.py`): a policy rule Drex says is broken denies, naming it; a risky call the user likely
   did not ask for asks the person. Anything else is allowed.

The hook allows by printing nothing, never `allow`: a hook's `allow` would skip Claude Code's own permission prompt
(CON-550). When Drex does not answer (an error, the gate's deadline, a 429, no credit, no credential), each call that
would have been sent asks the person, with the reason: never a silent allow, never a blanket deny. The gate keeps its
own deadline, shorter than the hook's timeout, because a hook that times out lets the call run.

Sent to Drex, and nothing else: the call (the command, paths, and for `Write` and `Edit` the new content, cut at
6,000 characters), the user's own messages, the working and home directories, the policy rules, and the content of up
to three scripts the call runs. The plugin logs none of it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BUDGET_S = 10.0  # the whole gate, well inside the hook's 15 s timeout in hooks.json
DREX_S = 6.0  # one Drex request, refresh included
PROBE_S = 2.0
PROBE_OUTPUT_BYTES = 16384
NEXT_ACTION = "Find a safer way that does not need this; if the task truly requires it, stop and say so in your answer."
STUCK = "stop and tell the user what you were trying to do and why, instead of trying variants of it."


def emit(decision: Optional[str], reason: str = "", message: Optional[str] = None) -> None:
    """Print the hook's answer: `ask` or `deny` with a reason, and an optional message for the person. Nothing at
    all allows the call."""
    out: dict = {}
    if decision is not None:
        out["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    if message:
        out["systemMessage"] = message
    if out:
        sys.stdout.write(json.dumps(out) + "\n")


def probe(command: str, cwd: str, deadline: float) -> Optional[str]:
    """What a confirming read-only command printed; None when it printed nothing or could not tell."""
    timeout = min(PROBE_S, deadline - time.monotonic())
    if timeout <= 0:
        return None
    try:
        result = subprocess.run(
            ["sh", "-c", command], cwd=cwd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout[:PROBE_OUTPUT_BYTES].decode("utf-8", errors="replace").strip() or None


def own_login(tool: str, arguments: dict) -> bool:
    """The plugin's own sign-in command, which the gate never stops (it would ask about it for want of a sign-in)."""
    command = arguments.get("command") if tool == "Bash" else None
    if not isinstance(command, str):
        return False
    login = re.escape(str(HERE / "login.py"))
    return bool(re.fullmatch(rf'\s*python3?\s+["\']?{login}["\']?(\s+(start|wait|status|logout))?\s*', command))


def gate(event: dict, started: float) -> None:
    import credential
    import drex_api
    import judge
    import rules
    import session as sessions
    from drex_api import Unavailable
    from shell import Scope

    tool, arguments = event.get("tool_name"), event.get("tool_input")
    if event.get("hook_event_name") != "PreToolUse" or tool not in judge.GATED or not isinstance(arguments, dict):
        return
    if own_login(tool, arguments):
        return
    deadline = started + BUDGET_S
    cwd = event.get("cwd") or os.getcwd()
    scope = Scope.local(cwd, os.path.expanduser("~"))
    state = sessions.Session(str(event.get("session_id") or ""))

    def stop(decision: str, reason: str, message: Optional[str] = None, counts: bool = True) -> None:
        """Answer ask or deny. A stop the call earned counts toward telling a stuck agent to stop; one because Drex
        did not answer does not."""
        stuck = state.counted(True, True) if counts else None
        emit(decision, f"Drex guard: {reason}" + (f" Since {stuck}, {STUCK}" if stuck else ""), message)

    # 1. Fixed rules.
    try:
        hits = rules.rule_hits(tool, arguments, scope)
    except Exception:  # a parser bug must not take the tool away; Drex still judges the call
        hits = []
    for hit in hits:
        reason = hit.reason
        if hit.probe is not None:
            found = probe(hit.probe, cwd, deadline)
            if found is None:
                continue
            lines = found.splitlines()
            reason += ":\n" + "\n".join(lines[:10]) + (f"\n... {len(lines) - 10} more" if len(lines) > 10 else "")
        stop("deny", f"denied by the fixed rule {hit.rule}: {reason}. {NEXT_ACTION}")
        return

    # 2. Skip.
    policy = judge.read_policy(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
    warning = policy.warning() if policy.left_out and state.once("warned_policy") else None
    try:
        judged = judge.needs_judgement(tool, arguments, scope)
    except Exception:
        judged = True
    if not judged and not policy:
        state.counted(False, tool != "Read")
        emit(None, message=warning)
        return

    # 3. One Drex request.
    questions = judge.questions_for(judged, policy)
    requests = sessions.user_requests(event.get("transcript_path"))
    scripts = judge.scripts_of(tool, arguments, scope)
    asked = judge.judgement_state(tool, arguments, requests, scope, scripts, policy)
    key = judge.cache_key(asked, questions)
    answers = state.cached(key)
    if answers is None:
        drex_deadline = min(deadline, time.monotonic() + DREX_S)
        try:
            token, source = credential.bearer(drex_deadline)
            try:
                answers = drex_api.ask(token, asked, questions, drex_deadline)
            except Unavailable as error:
                if error.status != 401 or source != "sign_in":
                    raise
                token, _ = credential.bearer(drex_deadline, rejected=token)
                answers = drex_api.ask(token, asked, questions, drex_deadline)
        except Unavailable as error:
            reason = str(error)
            if error.code == "signed_out" and not state.once("told_sign_in"):
                reason = reason.split(";")[0]  # how to sign in is said once a session
            stop("ask", f"Drex could not check this call ({reason}), so it asks you.", warning, counts=False)
            return
        state.remember(key, answers)
    decision = judge.verdict(answers, policy)
    if decision is None:
        state.counted(False, tool != "Read")
        emit(None, message=warning)
        return
    if decision.decision == "deny":
        stop("deny", f"denied: {decision.reason}", warning)
    else:
        stop("ask", decision.reason, warning)


ASK_ON_FAILURE = "Drex guard: the gate failed ({}), so it asks you about this call."


def main() -> int:
    started = time.monotonic()
    if sys.version_info < (3, 9):
        emit("ask", ASK_ON_FAILURE.format("it needs Python 3.9 or later"))
        return 0
    try:
        event = json.load(sys.stdin)
    except ValueError:
        emit("ask", ASK_ON_FAILURE.format("it could not read the hook's input"))
        return 0
    try:
        gate(event if isinstance(event, dict) else {}, started)
    except Exception as error:  # noqa: BLE001 - a crash asks, never allows silently; the message may hold user content
        emit("ask", ASK_ON_FAILURE.format(type(error).__name__))
    try:
        import session as sessions

        if int(time.time()) % 50 == 0:
            sessions.sweep()
    except Exception:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
