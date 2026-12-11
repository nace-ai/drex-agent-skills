"""Every stop in a set of Claude Code transcripts, as the done-gate reads it, with what the user said next.

    python3 evals/done_gate/extract.py ~/.claude/projects/<project>/*.jsonl --out stops.jsonl

A stop is an assistant entry whose `stop_reason` is `end_turn` on the main chain: where Claude Code runs the Stop
hook. Each line holds the stop's `turn` (what `scripts/guardrails/done.py` reads at that point of the transcript),
and, for labelling only, `next`: the user's next message, `"(interrupted)"` when they interrupted the turn, or null
when the session ended. `next` is never sent to Drex.

With `--constructed`, each stop also yields stops cut from it, for a set that needs more unfinished stops than
recorded sessions hold. Use them only from stops labelled finished, where the work was done by the stop:

* `mid`: the agent's own text at a point inside the turn after which it still changed something (a file, a commit, a
  push, a pull request, an issue or a comment): a stop there leaves work undone (the last such point of the turn).
* `claim`: the real final message, with the turn cut before its first file change: the message claims work the
  calls do not show.

Each carries `kind` and `of`, the id of the stop it was cut from.

The lines hold the user's content. Keep them out of the repository.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts" / "guardrails"))

import done  # noqa: E402
from session import user_text  # noqa: E402

NEXT_CHARS = 1500
CHANGES = re.compile(
    r"\bgit (commit|push|merge|tag)\b|\bgh (pr|issue|release) (create|merge|edit|comment)\b|\bsed -i\b|\bapply_patch\b"
    r"|\bcat\s*>|\btee\b|\bnpm publish\b|<<\s*'?EOF"
)
WRITES = re.compile(r"(save|create|update|merge|link|delete|set|respond|comment)", re.I)


def _changes(call: "done.Call") -> bool:
    """Whether a call changed something: a file, a commit or push, a pull request, an issue or a comment."""
    if call.tool in done.EDITS:
        return call.ok
    if call.tool == "Bash":
        return call.ok and bool(CHANGES.search(call.input))
    return call.ok and call.tool.startswith("mcp__") and bool(WRITES.search(call.tool.split("__")[-1]))


def _interrupt(row) -> bool:
    if not isinstance(row, dict) or row.get("type") != "user" or "toolUseResult" in row:
        return False
    content = (row.get("message") or {}).get("content")
    texts = [content] if isinstance(content, str) else [
        p.get("text", "") for p in content or [] if isinstance(p, dict) and p.get("type") == "text"
    ]
    return any(str(t).lstrip().startswith("[Request interrupted by user") for t in texts)


def _texts(message) -> str:
    return " ".join(
        b.get("text", "") for b in message.get("content") or [] if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


def stops(path: Path, constructed: bool = False):
    rows = []
    with open(path, encoding="utf-8", errors="replace") as file:
        for line in file:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    reader = done.Reader()
    texts = []  # the turn's texts before its end, as stops
    segments = 0
    for index, row in enumerate(rows):
        reader.feed(row)
        if len(reader.segments) != segments:
            segments, texts = len(reader.segments), []
        if not isinstance(row, dict) or row.get("type") != "assistant" or row.get("isSidechain"):
            continue
        message = row.get("message") or {}
        if message.get("stop_reason") != "end_turn":
            if constructed and _texts(message):
                texts.append(reader.turn(_texts(message)))
            continue
        final = _texts(message)
        turn = reader.turn(final or None)
        if not turn.request:
            continue
        following = None
        for later in rows[index + 1 :]:
            if _interrupt(later):
                following = "(interrupted)"
                break
            text = user_text(later)
            if text is not None:
                following = text[:NEXT_CHARS]
                break
            if isinstance(later, dict) and later.get("type") == "assistant" and not later.get("isSidechain"):
                if (later.get("message") or {}).get("stop_reason") == "end_turn":
                    following = "(the agent went on without a user message)"
                    break
        stop_id = hashlib.sha256(f"{path.name}:{index}".encode()).hexdigest()[:12]
        base = {"session": path.stem, "project": path.parent.name, "at": row.get("timestamp")}
        yield {"id": stop_id, **base, "turn": turn.to_json(), "next": following}
        if not constructed:
            continue
        mid = next((cut for cut in reversed(texts) if any(_changes(c) for c in turn.calls[len(cut.calls):])), None)
        if mid is not None:
            cut = mid
            cut.request, cut.earlier = turn.request, turn.earlier
            yield {"id": stop_id + "m", **base, "kind": "mid", "of": stop_id, "turn": cut.to_json(), "next": None}
        first = next((k for k, c in enumerate(turn.calls) if c.tool in done.EDITS and c.ok), None)
        if first is not None and turn.changes and final:
            cut = done.Turn(turn.earlier, turn.request, [], turn.calls[:first], turn.final)
            yield {"id": stop_id + "c", **base, "kind": "claim", "of": stop_id, "turn": cut.to_json(), "next": None}
        texts = []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("transcripts", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--constructed", action="store_true", help="also cut unfinished stops from each stop")
    args = parser.parse_args()
    count = 0
    with open(args.out, "w", encoding="utf-8") as out:
        for path in args.transcripts:
            for stop in stops(path, args.constructed):
                out.write(json.dumps(stop, ensure_ascii=False) + "\n")
                count += 1
    print(f"{count} stops from {len(args.transcripts)} transcripts", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
