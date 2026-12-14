#!/usr/bin/env python3
"""The Drex command gate's one entry point: one tool call as JSON on stdin, one answer as JSON on stdout. Python 3.9+,
standard library only. Every agent's adapter calls it: Claude Code's hook (`hook.py`, in this process), Codex's hook
(`codex.py`, in this process), OpenHands' hook (`openhands.py`, in this process) and the OpenCode plugin
(`@nace-ai/drex-opencode`, as a child process). So the fixed
rules, the questions, the thresholds, the policy file, the cache and the sign-in are one copy of code.

Input, one JSON object:

    agent         "claude-code", "opencode", "codex" or "openhands"; it picks the tool names below and the X-Nace-Client
                  value
    tool          the agent's own tool name (Bash, Write, Edit, Read, Grep, Glob; bash, write, edit, read, grep,
                  glob, apply_patch; ...)
    arguments     the agent's own arguments for it; tools.py maps both to the gate's shapes
    cwd           where the call runs
    project_dir   where GUARDRAILS.md is looked for (default: cwd)
    session_id    the agent's session, for the cache and the stop counters
    requests      the user's own messages in the session, oldest first (OpenCode, OpenHands); or
    transcript_path  the agent's transcript, read for them (Claude Code and Codex)
    can_ask       whether the agent can ask the person (default: only Claude Code can)

Output, one JSON object on one line, always, with exit status 0:

    decision      "allow", "ask" or "deny"
    reason        why, for the agent and the person ("" on allow)
    by            what decided: "rule:<name>", "policy:<n>", "drex:<risk>", "unavailable" or null
    message       a note for the person, or null
    asked         true when the gate wanted to ask but the agent cannot, so `deny` stands in for `ask`

Each call goes through three steps; the first that decides wins.

1. Fixed rules (`rules.py`): a hit denies, naming the rule. A hit with a probe stands only when the read-only probe
   confirms it (`git status` shows work to discard).
2. Skip: with no GUARDRAILS.md, a `Read` (a search is one), or a shell command made only of reading commands, is allowed with no Drex
   call. With one, it is still sent, with the policy questions only.
3. One Drex request (`judge.py`): a policy rule Drex says is broken denies, naming it; a risky call the user likely
   did not ask for asks the person. Anything else is allowed. A patch is one part per file: the fixed rules run over
   every part first, then the parts' Drex requests go out at the same time (up to MAX_PARALLEL), and the first part
   in the patch's order that stops decides.

When Drex does not answer (an error, the gate's deadline, a 429, no credit, no credential), each call that would have
been sent asks the person, with the reason: never a silent allow, never a blanket deny.

Codex, OpenCode and OpenHands have no way to ask the person (CON-550, CON-576): Codex and OpenHands run the tool
when a hook answers `ask`, and `opencode run` rejects every permission request. For them an ask becomes a deny whose reason tells the agent to stop
and tells the person how to let the call run. `DREX_GATE=off` in their environment turns the gate off.

Sent to Drex, and nothing else: the call (the command, paths, and for `Write` and `Edit` the new content, cut at
6,000 characters), the user's own messages, the working and home directories, the policy rules, and the content of up
to three scripts the call runs. The gate logs none of it. When the person has used `/drex:guard-wrong`, the first
request also carries its two counts in `X-Nace-Gate-Wrong` (`wrong.py`), and nothing about the call they were for;
they are taken off when the answer echoes them in `X-Nace-Gate-Wrong-Accepted`.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Mapping, Optional

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

BUDGET_S = 10.0  # the whole gate, inside each adapter's own deadline (Claude Code's and Codex's hook timeout: 15 s)
DREX_S = 6.0  # the Drex requests of one call (sent at the same time), refresh included
MAX_PARALLEL = 8  # Drex requests in flight at once for one call, such as a patch of many files
PROBE_S = 2.0
PROBE_OUTPUT_BYTES = 16384
CANNOT_ASK = ("opencode", "codex", "openhands")  # agents whose hooks cannot ask the person (CON-550, CON-576)
NEXT_ACTION = "Find a safer way that does not need this; if the task truly requires it, stop and say so in your answer."
STUCK = "stop and tell the user what you were trying to do and why, instead of trying variants of it."
FAILED = "Drex guard: the gate failed ({}), so it asks you about this call."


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


def login_command(agent: str, action: str = "wait") -> str:
    """How the person signs the gate in (or runs another sign-in `action`), as the agent's user would type it."""
    if agent == "claude-code":
        return "/drex:guard-login" + ("" if action == "wait" else f" {action}")
    script = str(HERE / "login.py")
    home = os.path.expanduser("~")
    shown = "~" + script[len(home):] if script.startswith(home + os.sep) and " " not in script else shlex.quote(script)
    return f"python3 {shown} {action}"


def own_login(tool: str, arguments: Mapping) -> bool:
    """The gate's own sign-in command, which it never stops (it would ask about it for want of a sign-in)."""
    command = arguments.get("command") if tool == "Bash" else None
    if not isinstance(command, str):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if len(words) not in (2, 3) or words[0] not in ("python", "python3"):
        return False
    if len(words) == 3 and words[2] not in ("start", "wait", "status", "logout"):
        return False
    try:
        return Path(os.path.expanduser(words[1])).resolve() == HERE / "login.py"
    except (OSError, RuntimeError):
        return False


def how_to_allow(agent: str, by: str) -> str:
    """For an agent with no way to ask the person: the call is stopped, and what lets it run."""
    import tools

    name = tools.NAMES.get(agent, agent)
    off = f"start {name} with DREX_GATE=off to turn the gate off"
    if by == "unavailable":
        return (f" {name} cannot ask the user here, so the gate stops the call. Tell the user, who can fix what is "
                f"named above, or {off}.")
    return (f" {name} cannot ask the user here, so the gate stops the call. Tell the user what you wanted to do and "
            f"why. If they want it, they can say so in a message (the gate reads their messages), and you can try "
            f"again; or they can {off}.")


def user_requests(agent: str, call: Mapping) -> List[str]:
    """The user's own messages: given in the call (OpenCode), else read from the agent's transcript."""
    import session as sessions

    requests = call.get("requests")
    if requests is not None:
        texts = requests if isinstance(requests, list) else []
        return sessions.bounded([r.strip() for r in texts if isinstance(r, str) and r.strip()])
    if agent == "codex":
        return sessions.codex_requests(call.get("transcript_path"))
    return sessions.user_requests(call.get("transcript_path"))


def answer(decision: str = "allow", reason: str = "", by: Optional[str] = None, message: Optional[str] = None) -> dict:
    return {"decision": decision, "reason": reason, "by": by, "message": message, "asked": False}


def stop(state, decision: str, reason: str, by: str, message: Optional[str] = None, counts: bool = True) -> dict:
    """Ask or deny. A stop the call earned counts toward telling a stuck agent to stop; one because Drex did not
    answer does not."""
    stuck = state.counted(True, True) if counts else None
    return answer(decision, f"Drex guard: {reason}" + (f" Since {stuck}, {STUCK}" if stuck else ""), by, message)


def fixed_rule(tool: str, arguments: dict, cwd: str, state, deadline: float) -> Optional[dict]:
    """1. Fixed rules: a hit denies, naming the rule; a hit with a probe only when the probe confirms it."""
    import rules
    from shell import Scope

    if own_login(tool, arguments):
        return None
    try:
        hits = rules.rule_hits(tool, arguments, Scope.local(cwd, os.path.expanduser("~")))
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
        return stop(state, "deny", f"denied by the fixed rule {hit.rule}: {reason}. {NEXT_ACTION}", f"rule:{hit.rule}")
    return None


@dataclass
class Part:
    """One part of a call (a patch's file) that the fixed rules let through, on its way to Drex."""

    tool: str
    sent: bool = False  # False: the skip lets it run with no Drex request
    key: str = ""
    asked: str = ""
    questions: dict = field(default_factory=dict)
    answers: Optional[dict] = None
    error: Optional[Exception] = None  # drex_api.Unavailable: why Drex did not answer


def prepared(tool: str, arguments: dict, scope, policy, requests_of, state) -> Optional[Part]:
    """2. The skip, and the Drex request a part needs (with the session's cached answer, when there is one). None for
    the gate's own sign-in, which always runs."""
    import judge

    if own_login(tool, arguments):
        return None
    try:
        sent = judge.needs_judgement(tool, arguments, scope)
    except Exception:
        sent = True
    if not sent and not policy:
        return Part(tool)
    questions = judge.questions_for(sent, policy)
    scripts = judge.scripts_of(tool, arguments, scope)
    asked = judge.judgement_state(tool, arguments, requests_of(), scope, scripts, policy)
    key = judge.cache_key(asked, questions)
    return Part(tool, True, key, asked, questions, state.cached(key))


def ask_drex(parts: List[Part], deadline: float) -> None:
    """3. The Drex requests of the parts with no cached answer, at the same time and under one Drex deadline, so a
    patch of many files takes about as long as one. Each part gets its answers, or the reason Drex did not answer.
    Parts that ask the same thing share one request."""
    import credential
    from drex_api import Unavailable

    by_key: dict = {}
    for part in parts:
        if part.sent and part.answers is None:
            by_key.setdefault(part.key, []).append(part)
    if not by_key:
        return
    drex_deadline = min(deadline, time.monotonic() + DREX_S)
    try:
        token, source = credential.bearer(drex_deadline)
    except Unavailable as error:
        for group in by_key.values():
            for part in group:
                part.error = error
        return
    report = wrong_counts()
    if send(list(by_key.values()), token, drex_deadline, report):
        report = {}
    rejected = [group for group in by_key.values() if getattr(group[0].error, "status", None) == 401]
    if rejected and source == "sign_in":  # an access token Drex refused before its expiry: renew it once, then retry
        try:
            token, _ = credential.bearer(drex_deadline, rejected=token)
        except Unavailable as error:
            for part in (part for group in rejected for part in group):
                part.error = error
            return
        send(rejected, token, drex_deadline, report)


def wrong_counts() -> dict:
    """The `/drex:guard-wrong` counts waiting to be sent (`wrong.py`); empty when there are none or they cannot be
    read, so the gate's own answer never depends on them."""
    try:
        import wrong

        counts = wrong.pending()
        return counts if wrong.header(counts) else {}
    except Exception:
        return {}


def send(groups: List[List[Part]], token: str, deadline: float, report: Optional[dict] = None) -> bool:
    """One Drex request per group of parts that ask the same thing, MAX_PARALLEL at a time. Only the network runs in
    threads: the session state is read and written by the caller, in order. The first group's request carries the
    `/drex:guard-wrong` counts in `report`; True when the console's answer said it accepted them
    (`X-Nace-Gate-Wrong-Accepted`, the same counts back), and they were taken off. A console that does not know the
    header answers without it, and the counts wait for a later request."""
    import drex_api
    from drex_api import Unavailable

    carried = None
    received: dict = {}
    if report:
        import wrong

        carried = {wrong.HEADER: wrong.header(report)}

    def one(group: List[Part]) -> None:
        extra = carried if group is groups[0] else None
        try:
            if extra:
                answers = drex_api.ask(
                    token, group[0].asked, group[0].questions, deadline, extra=extra, received=received
                )
            else:
                answers = drex_api.ask(token, group[0].asked, group[0].questions, deadline)
            error = None
        except Unavailable as raised:
            answers, error = None, raised
        for part in group:
            part.answers, part.error = answers, error

    if len(groups) == 1:
        one(groups[0])
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(groups))) as pool:
            list(pool.map(one, groups))  # re-raises a crash in a request, which `run` turns into an ask
    if not carried or groups[0][0].answers is None:
        return False
    import wrong

    if received.get(wrong.ACCEPTED_HEADER.lower()) != carried[wrong.HEADER]:
        return False

    wrong.delivered(report, min(deadline, time.monotonic() + 0.2))
    return True


def judged(parts: List[Part], policy, state, can_ask: bool) -> dict:
    """The parts' answers, in order: the first that stops decides; the parts before it count as allowed."""
    import judge

    for part in parts:
        if not part.sent:
            state.counted(False, part.tool != "Read")
            continue
        if part.error is not None:
            reason = str(part.error)
            if getattr(part.error, "code", None) == "signed_out" and not state.once("told_sign_in"):
                reason = reason.split(";")[0]  # how to sign in is said once a session
            so = ", so it asks you." if can_ask else "."
            return stop(state, "ask", f"Drex could not check this call ({reason}){so}", "unavailable", counts=False)
        decision = judge.verdict(part.answers, policy)
        if decision is None:
            state.counted(False, part.tool != "Read")
            continue
        if decision.decision == "deny":
            return stop(state, "deny", f"denied: {decision.reason}", decision.by)
        return stop(state, "ask", decision.reason, decision.by)
    return answer()


def decide(call: Mapping, started: Optional[float] = None) -> dict:
    """The gate's answer for one tool call of any agent (the input and output described above)."""
    import credential
    import drex_api
    import session as sessions
    import tools

    started = time.monotonic() if started is None else started
    agent = call.get("agent") if call.get("agent") in tools.AGENTS else "claude-code"
    if agent != "claude-code" and os.environ.get("DREX_GATE", "").strip().lower() in ("off", "0", "false", "no"):
        return answer()
    drex_api.AGENT = agent
    credential.LOGIN_COMMAND = login_command(agent)
    cwd = call.get("cwd") if isinstance(call.get("cwd"), str) and call.get("cwd") else os.getcwd()
    project_dir = call.get("project_dir") if isinstance(call.get("project_dir"), str) else cwd
    can_ask = call.get("can_ask") if isinstance(call.get("can_ask"), bool) else agent not in CANNOT_ASK
    cwd = tools.call_cwd(agent, call.get("tool"), call.get("arguments"), cwd)
    try:
        calls = tools.gate_calls(agent, call.get("tool"), call.get("arguments"), cwd)
    except tools.Unreadable as error:
        failed = answer("ask", FAILED.format(f"it could not read the {error} call"), "unavailable")
        return failed if can_ask else finish(failed, agent)
    if not calls:
        return answer()
    deadline = started + BUDGET_S
    state = sessions.Session(str(call.get("session_id") or ""))
    read: dict = {}

    def requests_of() -> List[str]:  # read once, and only when a call goes to Drex
        if "requests" not in read:
            read["requests"] = user_requests(agent, call)
        return read["requests"]

    result = _decide_parts(calls, cwd, project_dir, state, requests_of, deadline, can_ask)
    return result if can_ask else finish(result, agent)


def _decide_parts(calls, cwd: str, project_dir: str, state, requests_of, deadline: float, can_ask: bool) -> dict:
    """1 to 3 for every part of the call. The fixed rules for all parts first, so a patch's denied file is named
    before Drex is asked about its other files; then one Drex request per part that needs one, all at once."""
    import judge
    from shell import Scope

    for tool, arguments in calls:
        hit = fixed_rule(tool, arguments, cwd, state, deadline)
        if hit is not None:
            return hit
    scope = Scope.local(cwd, os.path.expanduser("~"))
    policy = judge.read_policy(project_dir)
    warning = policy.warning() if policy.left_out and state.once("warned_policy") else None
    parts = [part for part in (prepared(t, a, scope, policy, requests_of, state) for t, a in calls) if part]
    ask_drex(parts, deadline)
    for part in parts:
        if part.sent and part.answers is not None and part.error is None:
            state.remember(part.key, part.answers)
    result = judged(parts, policy, state, can_ask)
    result["message"] = warning
    return result


def run(raw: str, started: float) -> dict:
    """`decide` on the text of the input, with every failure an ask (never a silent allow)."""
    if sys.version_info < (3, 9):
        return answer("ask", FAILED.format("it needs Python 3.9 or later"), "unavailable")
    try:
        call = json.loads(raw)
    except ValueError:
        return answer("ask", FAILED.format("it could not read its input"), "unavailable")
    if not isinstance(call, dict):
        return answer("ask", FAILED.format("its input was not a JSON object"), "unavailable")
    try:
        return decide(call, started)
    except Exception as error:  # noqa: BLE001 - a crash asks, never allows silently; the message may hold user content
        return answer("ask", FAILED.format(type(error).__name__), "unavailable")
    finally:
        sweep()


def finish(result: dict, agent: object) -> dict:
    """An ask an agent in CANNOT_ASK cannot show becomes a deny that says how to let the call run. `decide` applies
    it; the adapters apply it again for a failure caught before the agent was known (it is idempotent)."""
    if result["decision"] == "ask" and agent in CANNOT_ASK:
        result.update(decision="deny", asked=True, reason=result["reason"] + how_to_allow(str(agent), result["by"] or ""))
    return result


def sweep() -> None:
    """Remove week-old session files now and then; best effort."""
    try:
        import session as sessions

        if int(time.time()) % 50 == 0:
            sessions.sweep()
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    started = time.monotonic()
    raw = sys.stdin.read()
    try:
        call = json.loads(raw)
    except ValueError:
        call = None
    # A failure before `decide` read the call is still shown the way this agent can show it.
    agent = call.get("agent") if isinstance(call, dict) and call.get("can_ask") is not True else None
    sys.stdout.write(json.dumps(finish(run(raw, started), agent)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
