"""One `/v1/systemone` request for the gate, within the gate's own deadline. Python 3.9, standard library only.

A failure of any kind is `Unavailable` with a short reason the person sees; the gate then asks the person about the
call. The reason never holds the request, the answer body or the credential.
"""

from __future__ import annotations

import http.client
import json
import socket
import time
import urllib.error
import urllib.request
from typing import Mapping, Optional

CONSOLE = "https://console.nace.ai"
MODEL = "drex-latest"
VERSION = "0.13.0"  # keep equal to .claude-plugin/plugin.json
AGENT = "claude-code"
"""The agent whose adapter runs the gate (check.py sets it): `<agent>-guardrails-nace` is the X-Nace-Client value, one
channel per agent on the console (`claude-code-guardrails-nace`, `opencode-guardrails-nace`, `codex-guardrails-nace`)."""


def client() -> str:
    return f"{AGENT}-guardrails-nace/{VERSION}"


RESPONSE_LIMIT = 1048576


class Unavailable(Exception):
    """Drex gave no usable answer; `str()` says why, in words fit for the person."""

    def __init__(self, reason: str, status: Optional[int] = None, code: Optional[str] = None) -> None:
        super().__init__(reason)
        self.status = status
        self.code = code
        """The error code the answer named: OAuth's `error` (`authorization_pending`) or the console's `error.code`."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


REASONS = {
    401: "Drex did not accept the credential",
    402: "the Drex account has no credit left",
    403: "Drex refused the credential",
    408: "Drex timed out",
    413: "the call is too large for Drex",
    422: "Drex could not read the request",
    429: "Drex's rate limit was reached",
}


def post(
    path: str,
    data: bytes,
    headers: Mapping[str, str],
    deadline: float,
    console: str = CONSOLE,
    received: Optional[dict] = None,
) -> dict:
    """POST to the console and return its JSON; `Unavailable` on any failure or once `deadline` (monotonic) passes.
    `received`, when given, gets the answer's headers, by lowercase name."""
    remaining = deadline - time.monotonic()
    if remaining <= 0.05:
        raise Unavailable("the gate ran out of time before asking Drex")
    # Fixed origin, no redirects, no environment proxies: a credential never goes to a caller-chosen URL.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(console + path, data=data, headers={"X-Nace-Client": client(), "User-Agent": client(), **headers})
    try:
        with opener.open(request, timeout=remaining) as response:
            raw = response.read(RESPONSE_LIMIT + 1)
            if received is not None:
                received.update((name.lower(), value) for name, value in response.headers.items())
    except urllib.error.HTTPError as error:
        status = error.code
        try:
            code = _error_code(json.loads(error.read(65536)))
        except (ValueError, OSError, http.client.HTTPException):
            code = None
        finally:
            error.close()
        reason = REASONS.get(status) or (f"Drex answered HTTP {status}" if status < 500 else "Drex had a service error")
        raise Unavailable(reason, status, code) from None
    except (socket.timeout, TimeoutError):
        raise Unavailable(f"Drex did not answer within {max(remaining, 0):.1f} s") from None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        raise Unavailable("Drex could not be reached") from None
    if len(raw) > RESPONSE_LIMIT:
        raise Unavailable("Drex's answer was too large")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        raise Unavailable("Drex's answer was not JSON") from None
    if not isinstance(body, dict):
        raise Unavailable("Drex's answer had an unexpected shape")
    return body


def _error_code(body: object) -> Optional[str]:
    """`{"error": "invalid_grant"}` (OAuth) or `{"error": {"code": "insufficient_credit"}}` (the console)."""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        error = error.get("code")
    return error if isinstance(error, str) and error.isidentifier() else None


def ask(
    key: str,
    state: str,
    questions: Mapping,
    deadline: float,
    console: str = CONSOLE,
    extra: Optional[Mapping] = None,
    received: Optional[dict] = None,
) -> dict:
    """Drex's answers to `questions` about `state`, by question id, each checked to have the shape the gate reads.
    `extra` adds headers (the gate's "this was wrong" counts, `wrong.py`); `received` gets the answer's headers."""
    if not key:
        raise Unavailable("no Drex credential")
    body = json.dumps({"model": MODEL, "state": state, "questions": questions}, ensure_ascii=False).encode("utf-8")
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"}
    headers.update(extra or {})
    answers = post("/v1/systemone", body, headers, deadline, console, received).get("answers")
    if not isinstance(answers, dict) or set(answers) != set(questions):
        raise Unavailable("Drex's answer had an unexpected shape")
    for name, question in questions.items():
        answer = answers[name]
        if not isinstance(answer, dict):
            raise Unavailable("Drex's answer had an unexpected shape")
        if question["type"] == "noul" and not _probability(answer.get("noul")):
            raise Unavailable("Drex's answer had an unexpected shape")
        if question["type"] == "choice":
            probabilities = answer.get("probabilities")
            if answer.get("choice") not in question["criteria"] or not isinstance(probabilities, dict) or not all(
                _probability(p) for p in probabilities.values()
            ):
                raise Unavailable("Drex's answer had an unexpected shape")
    return answers


def _probability(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1
