"""The Drex done-gate: Claude Code's Stop hook. Python 3.9+, standard library only. `scripts/done-hook.sh` starts it
only when the plugin's `done_gate` setting is on.

When the agent stops, one Drex request asks whether the user's request is done in the turn's changes and tool calls,
whether the final message claims tests pass without a run that shows it, whether tests were weakened, whether
placeholders were left, and whether the agent handed the turn back on purpose (a question, or a part it says it did
not do and why). When something is missing and the agent did not hand back, the hook answers `decision: "block"` with
what is missing as the reason, and exit 0, so the agent goes on (exit code 2 once failed to, anthropics/claude-code
#10412). What the turn holds is read by `done.py`.

It only ever makes the agent continue, never stop. It lets the stop stand when:

* the turn made no tool call (a reply, not work);
* it already blocked 2 stops in a row: `stop_hook_active` says the agent is continuing because of a Stop hook, and
  the count of this hook's blocks since the last stop it let stand is kept in the session's file;
* Drex does not answer, or the gate's deadline passes, or anything fails.

Sent to Drex, and nothing else: the user's latest messages, what the turn's `Write` and `Edit` calls changed, the turn's
tool calls with the end of their output, and the final message, each trimmed. The plugin logs none of it.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BUDGET_S = 12.0  # the whole hook, inside the 20 s timeout in hooks.json
DREX_S = 10.0
MAX_BLOCKS = 2  # consecutive blocks before the hook lets the agent stop whatever Drex says


def emit(reason: Optional[str] = None, message: Optional[str] = None) -> None:
    out: dict = {}
    if reason:
        out["decision"] = "block"
        out["reason"] = reason
    if message:
        out["systemMessage"] = message
    if out:
        sys.stdout.write(json.dumps(out) + "\n")


def check(event: dict, started: float) -> None:
    import credential
    import done
    import drex_api
    import session as sessions
    from drex_api import Unavailable

    if event.get("hook_event_name") not in (None, "Stop"):
        return
    state = sessions.Session(str(event.get("session_id") or ""))
    with state.held() as saved:
        if not event.get("stop_hook_active"):
            saved["done_blocks"] = 0
        blocks = int(saved.get("done_blocks") or 0)
    if blocks >= MAX_BLOCKS:
        return
    final = event.get("last_assistant_message")
    turn = done.read_turn(event.get("transcript_path"), final if isinstance(final, str) else None)
    if not turn.request or not turn.calls:
        return
    deadline = min(started + BUDGET_S, time.monotonic() + DREX_S)
    try:
        token, source = credential.bearer(deadline)
        questions = done.questions()
        try:
            answers = drex_api.ask(token, done.state(turn), questions, deadline)
        except Unavailable as error:
            if error.status != 401 or source != "sign_in":
                raise
            token, _ = credential.bearer(deadline, rejected=token)
            answers = drex_api.ask(token, done.state(turn), questions, deadline)
    except Unavailable as error:
        if state.once("told_done_unavailable"):
            emit(message=f"Drex done-gate: could not check this stop ({str(error).split(';')[0]}), so it let it stand.")
        return
    found = done.missing(answers)
    with state.held() as saved:
        saved["done_blocks"] = blocks + 1 if found else 0
    if found:
        emit(done.reason(found))


def main() -> int:
    started = time.monotonic()
    if sys.version_info < (3, 9):
        return 0
    try:
        event = json.load(sys.stdin)
        check(event if isinstance(event, dict) else {}, started)
    except Exception:  # noqa: BLE001 - any failure lets the agent stop; the message may hold user content
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
