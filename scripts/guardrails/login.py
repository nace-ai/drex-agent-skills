#!/usr/bin/env python3
"""Sign the Drex command gate in to Drex with the console's device flow. Python 3.9+, standard library only.

    python3 login.py start      print a code and a link, then wait for approval in the background
    python3 login.py wait       start, and wait here until the sign-in finishes (a terminal)
    python3 login.py status     say whether the gate has a credential
    python3 login.py logout     revoke the sign-in on the console and forget it here

The sign-in creates a Drex account on first use, with its signup credit. Tokens are kept in
~/.config/drex/guard-sign-in.json, readable by you only. An API key, when set, is used instead: the Claude Code plugin's
`api_key` setting, then `DREX_API_KEY`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import credential  # noqa: E402
from credential import CLIENT_ID, DEVICE_GRANT, OLD_CLIENT_FILE, PENDING_FILE, SCOPE, Store  # noqa: E402
from drex_api import Unavailable  # noqa: E402

SLOW_DOWN_S = 5
REQUEST_S = 30.0


def command(action: str = "wait") -> str:
    """This command as the user types it: the plugin's slash command inside Claude Code, else python3 and this file."""
    import check

    return check.login_command("claude-code" if os.environ.get("CLAUDE_PLUGIN_ROOT") else "other", action)


def _deadline() -> float:
    return time.monotonic() + REQUEST_S


def start(store: Store) -> dict:
    """Ask the console for a device code; keep what the poller needs in the pending file."""
    (store.home / OLD_CLIENT_FILE).unlink(missing_ok=True)
    code = credential.form("/oauth/device_authorization", {"client_id": CLIENT_ID, "scope": SCOPE}, _deadline(), store.console)
    for field in ("device_code", "user_code", "verification_uri"):
        if not isinstance(code.get(field), str):
            raise Unavailable("the console's device code answer had an unexpected shape")
    pending = {
        "console": store.console,
        "client_id": CLIENT_ID,
        "device_code": code["device_code"],
        "interval": int(code.get("interval") or 5),
        "expires_at": time.time() + int(code.get("expires_in") or 600),
        "state": "waiting",
    }
    credential.write_private(store.home / PENDING_FILE, pending)
    return code


def poll(store: Store) -> str:
    """Poll until the person approves, declines or the code expires; the outcome is kept in the pending file."""
    path = store.home / PENDING_FILE
    pending = credential.read_json(path)
    if not pending or pending.get("console") != store.console:
        return "no sign-in was started"
    interval = int(pending.get("interval") or 5)
    fields = {"grant_type": DEVICE_GRANT, "device_code": pending["device_code"], "client_id": pending["client_id"]}
    while time.time() < float(pending["expires_at"]):
        time.sleep(interval)
        if (credential.read_json(path) or {}).get("device_code") != pending["device_code"]:
            return "a newer sign-in replaced this one"
        try:
            tokens = credential.form("/oauth/token", fields, _deadline(), store.console)
        except Unavailable as error:
            if error.status not in (400, 401):
                continue  # a dropped connection or a 5xx does not end a sign-in the person may be finishing
            outcome = error.code
            if outcome == "authorization_pending":
                continue
            if outcome == "slow_down":
                interval += SLOW_DOWN_S
                continue
            return _finish(path, pending, {"access_denied": "declined", "expired_token": "expired"}.get(outcome, "failed"))
        if not isinstance(tokens.get("access_token"), str) or not isinstance(tokens.get("refresh_token"), str):
            return _finish(path, pending, "failed")
        with credential.locked(store.lock_path):
            store.save(tokens, pending["client_id"])
        return _finish(path, pending, "signed_in")
    return _finish(path, pending, "expired")


def _finish(path: Path, pending: dict, state: str) -> str:
    pending = dict(pending, state=state, device_code="")
    credential.write_private(path, pending)
    return state


def status(store: Store) -> str:
    if os.environ.get("CLAUDE_PLUGIN_OPTION_API_KEY", "").strip():
        return "The gate uses the plugin's API key setting."
    if os.environ.get("DREX_API_KEY", "").strip():
        return "The gate uses DREX_API_KEY from the environment."
    saved = store.read()
    if saved is not None:
        return f"The gate is signed in to Drex at {store.console}."
    pending = credential.read_json(store.home / PENDING_FILE) or {}
    state = pending.get("state")
    if state == "waiting" and float(pending.get("expires_at") or 0) > time.time():
        return "A sign-in is waiting for approval in the browser."
    if state in ("declined", "expired", "failed"):
        return f"The last sign-in {state}. Run {command()} to start again."
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        # Claude Code exports the plugin's settings to its hooks, not to this command, so a key saved there is not
        # seen here; the hooks still use it.
        return (f"The gate is not signed in here. Run {command()}, or set DREX_API_KEY. A key saved in the plugin's API "
                "key setting (/plugin configure drex) is not visible to this command, but the hooks use it.")
    return f"The gate is not signed in. Run {command()}, or set DREX_API_KEY."


def logout(store: Store) -> str:
    saved = store.read()
    if saved is None:
        return "The gate was not signed in."
    with credential.locked(store.lock_path):
        try:
            credential.form(
                "/oauth/revoke",
                {"token": saved["refresh_token"], "token_type_hint": "refresh_token", "client_id": saved["client_id"]},
                _deadline(),
                store.console,
            )
            revoked = True
        except Unavailable:
            revoked = False
        store.forget()
    return "Signed out." if revoked else "Signed out here; the console could not be reached, so disconnect the app " \
        "under Connected apps in the console too."


def main(argv: Optional[list] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    action = argv[0] if argv else "start"
    store = Store()
    try:
        if action in ("start", "wait"):
            code = start(store)
            link = code.get("verification_uri_complete") or code["verification_uri"]
            print(f"Open {link}")
            print(f"Check that the page shows the code {code['user_code']}, sign in (Google or GitHub gets the signup "
                  "credit), and approve. The code expires in "
                  f"{int(code.get('expires_in') or 600) // 60} minutes.")
            if action == "wait":
                outcome = poll(store)
                print(status(store) if outcome == "signed_in" else f"The sign-in {outcome}.")
                return 0 if outcome == "signed_in" else 1
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "poll"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, close_fds=True,
            )
            print(f"The gate picks up the sign-in once you approve. Check with {command('status')}.")
        elif action == "poll":
            poll(store)
        elif action == "status":
            print(status(store))
        elif action == "logout":
            print(logout(store))
        else:
            print(__doc__.strip(), file=sys.stderr)
            return 2
        return 0
    except Unavailable as error:
        print(f"Drex sign-in: {error}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
