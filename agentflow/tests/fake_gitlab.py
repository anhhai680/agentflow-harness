"""A loopback GitLab for the tests (issue-279), in the manner of `fake_ado.py`.

It answers only what `reply` scripted (anything else is a 404) and records each request, with whether a token came and
never its value.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping


def env(fake: "FakeGitLab") -> dict[str, str]:
    """The environment that makes `gitlab_http` talk to `fake`: its test seam, and the switch that allows the seam."""
    return {"AGENTFLOW_TESTING": "1", "AGENTFLOW_GITLAB_BASE": fake.url}


@dataclass
class _Reply:
    status: int
    body: object
    headers: dict[str, str]


class FakeGitLab:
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
        """Each request that arrived: method, path (raw), query (raw), token (a `PRIVATE-TOKEN` header came) and body
        (the parsed JSON, or None)."""
        with self._lock:
            return list(self._requests)

    def reply(
        self, method: str, path: str, status: int, body: object = None, headers: Mapping[str, str] | None = None
    ) -> None:
        """Script one reply for `(method, path)`; the replies of one key are served in order and the last one stays.
        `body` is None (empty), bytes, or JSON data."""
        with self._lock:
            self._replies.setdefault((method.upper(), path), []).append(_Reply(status, body, dict(headers or {})))

    def _take(self, method: str, path: str) -> _Reply:
        with self._lock:
            queue = self._replies.get((method, path))
            if not queue:
                return _Reply(404, {"message": "no scripted reply"}, {})
            return queue.pop(0) if len(queue) > 1 else queue[0]

    def __enter__(self) -> "FakeGitLab":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # silence the test output
                return

            def _serve(self) -> None:
                path, _, query = self.path.partition("?")
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with fake._lock:
                    fake._requests.append({"method": self.command, "path": path, "query": query,
                                           "token": "PRIVATE-TOKEN" in self.headers,
                                           "body": json.loads(sent) if sent else None})
                scripted = fake._take(self.command, path)
                body = scripted.body
                if body is None:
                    data = b""
                else:
                    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(scripted.status)
                for name, value in scripted.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if scripted.status != 304:  # a 304 has no body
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
            self._thread.join()
