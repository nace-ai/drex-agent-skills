"""The gate's Drex credential: an API key when one is set (the Claude Code plugin's `api_key` setting, then
`DREX_API_KEY`), else the tokens of a device sign-in.

`login.py` signs in once with the console's device flow (RFC 8628, docs/oauth.md "Sign in from an integration" in
the drex repository), as the console's first-party client `drex-command-gate`, which every install shares and the
console seeds (drex migration `20261211083342_drex_command_gate_client`, CON-583). The refresh token and the access token, good
for an hour, are kept in `~/.config/drex/guard-sign-in.json` (`$XDG_CONFIG_HOME/drex`), readable by its owner only,
so every hook process on the machine shares one access token.

The console revokes a whole sign-in when a spent refresh token is presented again, and Claude Code runs the hooks of
parallel tool calls at the same time. So a refresh runs under an exclusive lock on `guard.lock` and reads the stored
pair again once it holds it: one process rotates, the others take its result. The pattern is Intern's
(`nace-ai/intern`, `src/intern/free/credential.py` at 960ca230), without the keychain.

A hook never starts a sign-in: with no credential the gate asks the person about each call it would send to Drex.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
import urllib.parse
from pathlib import Path
from typing import Iterator, Optional, Tuple

import drex_api
from drex_api import CONSOLE, Unavailable

SIGN_IN_FILE = "guard-sign-in.json"
OLD_CLIENT_FILE = "guard-client.json"  # the client an install registered before CON-583; start() removes it
PENDING_FILE = "guard-pending.json"
LOCK_FILE = "guard.lock"
CLIENT_ID = "drex-command-gate"  # a sign-in keeps the client it was made with, so an older one still refreshes
SCOPE = "inference"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
EARLY_S = 60.0  # an access token this close to its expiry is renewed before it is sent
LOGIN_COMMAND = "/drex:guard-login"  # how the person signs in; check.py sets it for the agent that runs the gate
# An API key, first found wins: the Claude Code plugin's `api_key` setting, which Claude Code keeps in its credential
# store and exports to hook processes only, then DREX_API_KEY from the environment, which every agent can use.
API_KEY_SOURCES = ("CLAUDE_PLUGIN_OPTION_API_KEY", "DREX_API_KEY")


def config_home() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "drex"


def write_private(path: Path, data: dict) -> None:
    """Replace `path` with `data` as JSON, readable by its owner only, in one step: a reader sees the old file or the
    new one, never half of it."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as out:
        json.dump(data, out)
    os.replace(str(temporary), str(path))


def read_json(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


@contextlib.contextmanager
def locked(path: Path, deadline: Optional[float] = None) -> Iterator[None]:
    """Hold `path` exclusively across processes; `Unavailable` if another holds it past `deadline` (monotonic)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | (fcntl.LOCK_NB if deadline is not None else 0))
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Unavailable("another Drex sign-in refresh was still running") from None
                time.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def form(path: str, fields: dict, deadline: float, console: str = CONSOLE) -> dict:
    data = urllib.parse.urlencode(fields).encode("ascii")
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    return drex_api.post(path, data, headers, deadline, console)


class Store:
    """The sign-in on this machine: its console, client, refresh token and current access token."""

    def __init__(self, home: Optional[Path] = None, console: str = CONSOLE) -> None:
        self.home = home or config_home()
        self.console = console
        self.path = self.home / SIGN_IN_FILE
        self.lock_path = self.home / LOCK_FILE

    def read(self) -> Optional[dict]:
        saved = read_json(self.path)
        if not saved or saved.get("console") != self.console or not saved.get("refresh_token"):
            return None
        return saved

    def save(self, tokens: dict, client_id: str) -> dict:
        expires = tokens.get("expires_in")
        record = {
            "console": self.console,
            "client_id": client_id,
            "refresh_token": tokens["refresh_token"],
            "access_token": tokens["access_token"],
            "expires_at": time.time() + (expires if isinstance(expires, (int, float)) else 3600),
        }
        write_private(self.path, record)
        return record

    def forget(self) -> None:
        with contextlib.suppress(OSError):
            self.path.unlink()


def _usable(saved: Optional[dict], rejected: Optional[str] = None) -> bool:
    return (
        saved is not None
        and isinstance(saved.get("access_token"), str)
        and float(saved.get("expires_at") or 0) - EARLY_S > time.time()
        and saved["access_token"] != rejected
    )


def bearer(deadline: float, store: Optional[Store] = None, rejected: Optional[str] = None) -> Tuple[str, str]:
    """The credential to send and where it came from (`api_key` or `sign_in`). `Unavailable` when there is none, or
    when the console did not renew the sign-in. `rejected` is an access token Drex just refused, renewed even though
    it has not expired."""
    for name in API_KEY_SOURCES:
        key = os.environ.get(name, "").strip()
        if key:
            return key, "api_key"
    store = store or Store()
    saved = store.read()
    if saved is None:
        raise Unavailable(
            f"the gate is not signed in to Drex; set an API key or run {LOGIN_COMMAND}", code="signed_out"
        )
    if _usable(saved, rejected):
        return saved["access_token"], "sign_in"
    seen = saved["refresh_token"]
    with locked(store.lock_path, deadline):
        saved = store.read()  # another process may have renewed it meanwhile
        if saved is None:
            raise Unavailable(f"the Drex sign-in ended; run {LOGIN_COMMAND} again", code="signed_out")
        if saved["refresh_token"] != seen or _usable(saved, rejected):
            return saved["access_token"], "sign_in"
        return _refresh(store, saved, deadline)["access_token"], "sign_in"


def _refresh(store: Store, saved: dict, deadline: float) -> dict:
    fields = {"grant_type": "refresh_token", "refresh_token": saved["refresh_token"], "client_id": saved["client_id"]}
    try:
        tokens = form("/oauth/token", fields, deadline, store.console)
    except Unavailable as error:
        if error.status in (400, 401):  # invalid_grant or invalid_client: this sign-in is over
            store.forget()
            raise Unavailable(f"the Drex sign-in ended; run {LOGIN_COMMAND} again", code="signed_out") from None
        raise
    if not isinstance(tokens.get("access_token"), str) or not isinstance(tokens.get("refresh_token"), str):
        raise Unavailable("the console's token answer had an unexpected shape")
    return store.save(tokens, saved["client_id"])
