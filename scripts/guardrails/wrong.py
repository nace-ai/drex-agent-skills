#!/usr/bin/env python3
"""`/drex:guard-wrong`: tell Drex the command gate was wrong, as a count and nothing else. Python 3.9, standard library
only.

    python3 wrong.py stopped   the gate asked about or denied a call it should have let run
    python3 wrong.py missed    the gate let run a call it should have stopped
    python3 wrong.py status    the counts still waiting to be sent

The counts are kept in `~/.config/drex/guard-wrong.json` (`$XDG_CONFIG_HOME/drex`), readable by its owner only. This
command makes no request. The gate's next request to Drex carries them in one header,
`X-Nace-Gate-Wrong: stopped=<n>, missed=<n>`, and the gate takes them off once the console's answer echoes them in
`X-Nace-Gate-Wrong-Accepted`. No call,
path, message or rule text is kept or sent: only the two counts.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Dict, Mapping, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import credential  # noqa: E402

FILE = "guard-wrong.json"
LOCK_FILE = "guard-wrong.lock"
KINDS = ("stopped", "missed")
MOST = 99
"""Per kind, at most this many wait to be sent; the console refuses more in one header."""
HEADER = "X-Nace-Gate-Wrong"
ACCEPTED_HEADER = "X-Nace-Gate-Wrong-Accepted"
"""The console echoes the counts it accepted here; only those are taken off."""

WHAT = {
    "stopped": "the gate stopped a call it should have let run",
    "missed": "the gate let run a call it should have stopped",
}


def _paths() -> tuple:
    home = credential.config_home()
    return home / FILE, home / LOCK_FILE


def _read(path: Path) -> Dict[str, int]:
    saved = credential.read_json(path) or {}
    counts = {}
    for kind in KINDS:
        value = saved.get(kind)
        counts[kind] = min(value, MOST) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
    return counts


def pending() -> Dict[str, int]:
    """The counts waiting to be sent; zeros when there are none or the file cannot be read."""
    return _read(_paths()[0])


def add(kind: str) -> Dict[str, int]:
    """One more of `kind`, up to MOST; the counts after it."""
    path, lock = _paths()
    with credential.locked(lock, time.monotonic() + 2):
        counts = _read(path)
        counts[kind] = min(counts[kind] + 1, MOST)
        credential.write_private(path, counts)
    return counts


def header(counts: Mapping[str, int]) -> Optional[str]:
    """`stopped=<n>, missed=<n>`, or None when there is nothing to send."""
    if not any(counts.get(kind, 0) for kind in KINDS):
        return None
    return ", ".join(f"{kind}={counts.get(kind, 0)}" for kind in KINDS)


def delivered(counts: Mapping[str, int], deadline: float) -> None:
    """Take off the counts a request carried once the console accepted them; counts added meanwhile stay. Never raises: a count
    that cannot be taken off is sent again with a later request."""
    path, lock = _paths()
    try:
        with credential.locked(lock, deadline):
            left = _read(path)
            for kind in KINDS:
                left[kind] = max(left[kind] - counts.get(kind, 0), 0)
            credential.write_private(path, left)
    except Exception:
        pass


def _shown(counts: Mapping[str, int]) -> str:
    return f"{counts['stopped']} stopped, {counts['missed']} missed"


def main(argv) -> int:
    what = argv[0] if argv else ""
    if what in KINDS:
        try:
            counts = add(what)
        except Exception as error:
            print(f"The count was not kept: {error}.")
            return 1
        print(
            f"Counted: {WHAT[what]}. Only the count goes to Drex, with the gate's next request to Drex; this command "
            f"sent nothing. Waiting to be sent: {_shown(counts)}."
        )
        return 0
    if what == "status":
        counts = pending()
        if header(counts) is None:
            print("No counts are waiting to be sent.")
        else:
            print(f"Waiting to be sent with the gate's next request to Drex: {_shown(counts)}.")
        return 0
    print("Usage: /drex:guard-wrong stopped | missed | status")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
