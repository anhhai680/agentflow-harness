"""A scripted stand-in for Azure DevOps' REST API, for the tests of `ado_http` and the code built on it
(issue-156, slice A2; proposal section "Testing strategy").

`FakeAdo` is a context manager that serves `http://127.0.0.1:<port>/`. A test scripts replies per
`(method, path)` (the path as the client sent it, percent-encoded, with no query) and reads back what arrived in
`.requests`. A path with several scripted replies serves them in order and repeats the last one; a path with none is
a 404. `env(fake)` gives the two variables that point `ado_http` at it, and `SENTINEL` and `leaks` let a test prove
that a token never reaches a text.
"""

from __future__ import annotations

import base64
import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping

SENTINEL = "SENTINELpat0123456789abcdefghij"  # 20 to 256 ASCII letters and digits, like a real PAT
BODY_MAX = 1024 * 1024


def env(fake: "FakeAdo") -> dict[str, str]:
    """The environment that makes `ado_http` talk to `fake`: its test seam, and the switch that allows the seam."""
    return {"AGENTFLOW_ADO_BASE": fake.url, "AGENTFLOW_TESTING": "1"}


def leaks(*values: object) -> bool:
    """True when any value's text holds the sentinel token, or its base64 form (alone or in a Basic header)."""
    forms = []
    for secret in (SENTINEL, f":{SENTINEL}"):
        forms.append(secret)
        forms.append(base64.b64encode(secret.encode()).decode("ascii").rstrip("="))
    return any(form in str(value) for value in values for form in forms)


@dataclass
class _Reply:
    status: int
    body: object
    headers: dict[str, str] = field(default_factory=dict)


class FakeAdo:
    def __init__(self) -> None:
        self._replies: dict[tuple[str, str], list[_Reply]] = {}
        self._requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    @property
    def requests(self) -> list[dict[str, Any]]:
        """Each request that arrived: method, path (raw), query (raw), body (text), auth (an Authorization header
        came) and headers (lower-cased names)."""
        with self._lock:
            return list(self._requests)

    def reply(
        self,
        method: str,
        path: str,
        status: int,
        body: object = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Script one reply for `(method, path)`. `body` is None (empty), text, bytes, JSON data, or a callable that
        takes the recorded request and returns one of those."""
        with self._lock:
            self._replies.setdefault((method.upper(), path), []).append(_Reply(status, body, dict(headers or {})))

    def _take(self, method: str, path: str) -> _Reply | None:
        with self._lock:
            queue = self._replies.get((method, path))
            if not queue:
                return None
            return queue.pop(0) if len(queue) > 1 else queue[0]

    def _record(self, request: dict[str, Any]) -> None:
        with self._lock:
            self._requests.append(request)

    def __enter__(self) -> "FakeAdo":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # silence the test output
                return

            def _serve(self) -> None:
                path, _, query = self.path.partition("?")
                length = min(int(self.headers.get("Content-Length") or 0), BODY_MAX)
                text = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                request = {
                    "method": self.command,
                    "path": path,
                    "query": query,
                    "body": text,
                    "auth": "authorization" in {name.lower() for name in self.headers.keys()},
                    "headers": {name.lower(): value for name, value in self.headers.items()},
                }
                fake._record(request)
                scripted = fake._take(self.command, path)
                if scripted is None:
                    scripted = _Reply(404, {"message": "no scripted reply"})
                body = scripted.body(request) if callable(scripted.body) else scripted.body
                headers = dict(scripted.headers)
                if body is None:
                    data = b""
                elif isinstance(body, bytes):
                    data = body
                elif isinstance(body, str):
                    data = body.encode("utf-8")
                else:
                    data = json.dumps(body).encode("utf-8")
                    headers.setdefault("Content-Type", "application/json")
                self.send_response(scripted.status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _serve

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
