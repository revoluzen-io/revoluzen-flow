"""How the command line talks to a running Flow server.

A few requests need no account on your own computer, so a command signs in
only when it has an account to use or the server asks for one. The account comes from ``REVOLUZEN_FLOW_EMAIL`` and
``REVOLUZEN_FLOW_PASSWORD``, or is asked for when there is a terminal. The
password is never an argument, where other programs could read it.
"""

from __future__ import annotations

import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

EMAIL_ENV = "REVOLUZEN_FLOW_EMAIL"
PASSWORD_ENV = "REVOLUZEN_FLOW_PASSWORD"


class CommandFailed(Exception):
    """What went wrong, in words, for the person or the log."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class Server:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self._token = ""

    def call(self, method: str, path: str, data: dict | None = None, timeout: float | None = 30) -> Any:
        if not self._token and os.environ.get(EMAIL_ENV) and os.environ.get(PASSWORD_ENV):
            self._sign_in()
        try:
            return self._send(method, path, data, timeout)
        except CommandFailed as exc:
            if exc.status != 401 or self._token:
                raise
        self._sign_in()  # refused before it did anything, so asking again is safe
        return self._send(method, path, data, timeout)

    def _send(self, method: str, path: str, data: dict | None = None, timeout: float | None = 30) -> Any:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        body = json.dumps(data).encode() if data is not None else None
        request = urllib.request.Request(self.url + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return json.loads(reply.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            raise CommandFailed(_words(exc.read()) or f"The server answered {exc.code}.", exc.code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            raise CommandFailed(f"No answer from {self.url}: {getattr(exc, 'reason', None) or exc}") from None
        except ValueError:
            raise CommandFailed(f"{self.url} did not answer like a Flow server.") from None

    def _sign_in(self) -> None:
        email, password = os.environ.get(EMAIL_ENV, "").strip(), os.environ.get(PASSWORD_ENV, "")
        if not (email and password):
            if sys.stdin is None or not sys.stdin.isatty():
                raise CommandFailed(f"Set {EMAIL_ENV} and {PASSWORD_ENV} to sign in to {self.url}.")
            email = email or input("Email: ").strip()
            password = password or getpass.getpass("Password: ")
        try:
            reply = self._send("POST", "/api/auth/login", {"email": email, "password": password})
        except CommandFailed as exc:
            raise CommandFailed(f"Sign-in failed: {exc}") from None
        self._token = reply.get("token") or ""
        if not self._token:
            raise CommandFailed("Sign-in failed: the server gave no session.")

    def sign_out(self) -> None:
        if self._token:
            try:
                self._send("POST", "/api/auth/logout")
            except CommandFailed:
                pass  # the session ends by itself
            self._token = ""


def _words(raw: bytes) -> str:
    """The reason in a refusal, without the JSON around it."""
    try:
        reply = json.loads(raw.decode(errors="replace"))
    except ValueError:
        return ""
    detail = reply.get("detail") or reply if isinstance(reply, dict) else reply
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("detail") or detail.get("error") or ""
    return str(detail)


def ask(url: str, method: str, path: str, data: dict | None = None) -> Any:
    """One request. Ends the program with exit code 1 if it fails."""
    server = Server(url)
    try:
        return server.call(method, path, data)
    except CommandFailed as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    finally:
        server.sign_out()


def run_pipeline(url: str, pipeline_id: str, *, sample: bool = False) -> int:
    """Run a pipeline and wait for its end: this server answers when the run is over."""
    server = Server(url)
    how = "safety_mode=sample" if sample else "full_run=true"
    try:
        print(f"Running {pipeline_id}...", flush=True)
        run = server.call("POST", f"/api/execute/workflow/{urllib.parse.quote(pipeline_id, safe='')}?{how}",
                          timeout=None)
    except CommandFailed as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        server.sign_out()
    steps = list((run.get("step_results") or {}).values())
    worked = sum(1 for s in steps if s.get("status") == "success")
    print(f"Run {run.get('execution_id') or '-'}: {run.get('status')} ({worked} of {len(steps)} steps)")
    if run.get("status") == "success":
        return 0
    reasons = [s["error"] for s in steps if s.get("status") == "error" and s.get("error")]
    print(reasons[0] if reasons else run.get("message") or "The pipeline did not run to the end.", file=sys.stderr)
    return 1
