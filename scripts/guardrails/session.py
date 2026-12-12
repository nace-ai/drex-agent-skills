"""What the gate keeps between calls of one agent session, and the user's own messages in it.

Each hook call is a new process, and Claude Code runs the hooks of parallel tool calls at the same time (CON-550). So
the state is a per-session JSON file in the plugin's data directory, read and written under an exclusive lock:

* the answer cache (same call, same scripts, same policy, same requests: same answers);
* the stop counters: after 3 stops in a row or 20 in a session the reason tells the agent to stop and report
  (Intern's limits, after Claude Code's auto mode);
* whether the person has been told to sign in, or warned about a long policy file;
* for OpenHands only, the user's own messages (`record_request`): its hooks get no transcript, so its
  UserPromptSubmit hook hands each message over as it is sent (CON-576). The last 20, each cut at 4,000 characters,
  removed with the rest of the file after a week untouched.

It holds Drex's answers by a hash of what was asked, never the call; and the user's words only as said above.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path
from typing import Iterator, List, Optional

from credential import locked, read_json, write_private
from drex_api import Unavailable

MAX_CONSECUTIVE_STOPS = 3
MAX_TOTAL_STOPS = 20
CACHE_ENTRIES = 256
KEEP_DAYS = 7
LOCK_S = 1.0


def data_dir() -> Path:
    """`CLAUDE_PLUGIN_DATA`, which Claude Code creates before the first hook runs; else a cache folder."""
    base = os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.join(os.path.expanduser("~"), ".cache", "drex")
    return Path(base) / "guard"


class Session:
    """One session's state, changed only inside `with session.held() as state:`."""

    def __init__(self, session_id: str, base: Optional[Path] = None) -> None:
        name = re.sub(r"[^A-Za-z0-9_-]", "_", session_id or "unknown")[:128]
        self.base = base or data_dir()
        self.path = self.base / f"{name}.json"
        self.lock_path = self.base / f"{name}.lock"

    @contextlib.contextmanager
    def held(self) -> Iterator[dict]:
        """The state, written back on leaving. When another hook holds the lock too long, a state that is not saved:
        the gate then decides without its cache and counters rather than waiting."""
        lock = locked(self.lock_path, time.monotonic() + LOCK_S)
        try:
            lock.__enter__()
        except (Unavailable, OSError):
            yield {}
            return
        try:
            state = read_json(self.path) or {}
            yield state
            write_private(self.path, state)
        finally:
            lock.__exit__(None, None, None)

    def cached(self, key: str) -> Optional[dict]:
        state = read_json(self.path) or {}
        found = (state.get("cache") or {}).get(key)
        return found if isinstance(found, dict) else None

    def remember(self, key: str, answers: dict) -> None:
        with self.held() as state:
            cache = state.setdefault("cache", {})
            cache[key] = answers
            while len(cache) > CACHE_ENTRIES:
                cache.pop(next(iter(cache)))

    def counted(self, stopped: bool, resets: bool) -> Optional[str]:
        """Count a stop (or reset the run of stops after a call that changes something); what to tell the agent once
        it keeps making calls the gate stops."""
        with self.held() as state:
            if not stopped:
                if resets:
                    state["consecutive"] = 0
                return None
            state["consecutive"] = int(state.get("consecutive") or 0) + 1
            state["total"] = int(state.get("total") or 0) + 1
            if state["consecutive"] >= MAX_CONSECUTIVE_STOPS:
                return f"the gate has stopped {state['consecutive']} tool calls in a row"
            if state["total"] >= MAX_TOTAL_STOPS:
                return f"the gate has stopped {state['total']} tool calls in this session"
        return None

    def once(self, flag: str) -> bool:
        """True the first time a flag is raised in this session."""
        with self.held() as state:
            if state.get(flag):
                return False
            state[flag] = True
            return True


def sweep(base: Optional[Path] = None) -> None:
    """Remove the files of sessions untouched for a week; best effort."""
    base = base or data_dir()
    cutoff = time.time() - KEEP_DAYS * 86400
    with contextlib.suppress(OSError):
        for path in base.iterdir():
            with contextlib.suppress(OSError):
                if path.suffix in (".json", ".lock") and path.stat().st_mtime < cutoff:
                    path.unlink()


# -- the user's own messages ----------------------------------------------------------------------------------

_NOT_TYPED = (
    "<command-name>",
    "<local-command-stdout>",
    "<task-notification>",
    "<command-message>",
    "<local-command",
    "[Request interrupted by user",
)
MAX_REQUESTS = 20
MAX_REQUEST_CHARS = 4000


def bounded(texts: List[str]) -> List[str]:
    """The last 20 requests, each cut at 4,000 characters: what the gate sends Drex of the user's messages."""
    cut = [t if len(t) <= MAX_REQUEST_CHARS else t[:MAX_REQUEST_CHARS] + " [... cut]" for t in texts]
    return cut[-MAX_REQUESTS:]


def user_text(row: object) -> Optional[str]:
    """The text of a transcript entry when it is a message the user wrote, else None: never a tool result, hook
    feedback, a background-task notice, a compaction summary, a subagent's prompt or slash-command output (the filter
    CON-550 found)."""
    if not isinstance(row, dict) or row.get("type") != "user":
        return None
    if row.get("isMeta") or "toolUseResult" in row or row.get("isCompactSummary") or row.get("isSidechain"):
        return None
    if row.get("promptSource") == "system":
        return None
    message = row.get("message") or {}
    if not isinstance(message, dict) or message.get("role", "user") != "user":
        return None
    content = message.get("content")
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list):
        texts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
    else:
        return None
    text = "\n".join(t for t in texts if isinstance(t, str)).strip()
    if not text or text.lstrip().startswith(_NOT_TYPED):
        return None
    return text


def user_requests(transcript_path: Optional[str]) -> List[str]:
    """What the user asked in this session, oldest first: their own messages in Claude Code's transcript (`user_text`).
    The last 20, each cut at 4,000 characters."""
    found: List[str] = []
    try:
        file = open(transcript_path or "", encoding="utf-8", errors="replace")
    except (OSError, TypeError, ValueError):
        return found
    with file:
        for line in file:
            if '"user"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            text = user_text(row)
            if text is not None:
                found.append(text)
    return bounded(found)


def codex_user_text(row: object) -> Optional[str]:
    """The text of a rollout row when it is a message the user typed (`event_msg` / `item_completed` / `UserMessage`),
    else None."""
    payload = row.get("payload") if isinstance(row, dict) and row.get("type") == "event_msg" else None
    if not isinstance(payload, dict) or payload.get("type") != "item_completed":
        return None
    item = payload.get("item")
    if not isinstance(item, dict) or item.get("type") != "UserMessage" or not isinstance(item.get("content"), list):
        return None
    texts = [p.get("text") for p in item["content"] if isinstance(p, dict) and p.get("type") == "text"]
    return "\n".join(t for t in texts if isinstance(t, str)).strip() or None


def codex_requests(transcript_path: Optional[str]) -> List[str]:
    """What the user asked in a Codex session, oldest first, from its rollout file (one JSON object per line). Codex
    0.176 records each message the user typed as an `event_msg` whose `item_completed` item is a `UserMessage`; the
    `response_item` messages with role `user` also carry the context Codex adds itself (`<environment_context>`,
    AGENTS.md), so they are not read. The last 20, each cut at 4,000 characters."""
    found: List[str] = []
    try:
        file = open(transcript_path or "", encoding="utf-8", errors="replace")
    except (OSError, TypeError, ValueError):
        return found
    with file:
        for line in file:
            if '"UserMessage"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            text = codex_user_text(row)
            if text:
                found.append(text)
    return bounded(found)


def record_request(session_id: str, text: object, base: Optional[Path] = None) -> None:
    """Keep a message the user sent in an OpenHands session (its UserPromptSubmit hook), for `stored_requests`."""
    if not isinstance(text, str) or not text.strip():
        return
    with Session(session_id, base).held() as state:
        kept = state.get("requests")
        state["requests"] = bounded((kept if isinstance(kept, list) else []) + [text.strip()])


def stored_requests(session_id: str, base: Optional[Path] = None) -> List[str]:
    """The messages `record_request` kept for this session, oldest first."""
    kept = (read_json(Session(session_id, base).path) or {}).get("requests")
    return [t for t in kept if isinstance(t, str)] if isinstance(kept, list) else []
