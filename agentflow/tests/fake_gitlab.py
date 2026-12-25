"""A loopback GitLab for the tests (issue-279), in the manner of `fake_ado.py`.

It answers what `reply` scripted and, after `serve`, the merge request calls of one project (issue-280, C4) from the
`mrs` store; anything else is a 404. It records each request, with whether a token came and never its value.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping
from urllib.parse import parse_qsl, quote


def env(fake: "FakeGitLab") -> dict[str, str]:
    """The environment that makes `gitlab_http` talk to `fake`: its test seam, and the switch that allows the seam."""
    return {"AGENTFLOW_TESTING": "1", "AGENTFLOW_GITLAB_BASE": fake.url}


@dataclass
class _Reply:
    status: int
    body: object
    headers: dict[str, str]
    pause_s: float = 0


class FakeGitLab:
    def __init__(self) -> None:
        self._replies: dict[tuple[str, str], list[_Reply]] = {}
        self._requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = 0
        self.mrs: list[dict[str, Any]] = []
        self._served: tuple[str, int, int] | None = None

    def serve(self, project: str, *, user_id: int = 7, project_id: int = 11) -> None:
        """Answer C4's requests for `project` (its full path; letter case ignored, as GitLab does) and `GET user`."""
        self._served = (project, user_id, project_id)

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
        self, method: str, path: str, status: int, body: object = None, headers: Mapping[str, str] | None = None,
        *, pause_s: float = 0,
    ) -> None:
        """Script one reply for `(method, path)`; the replies of one key are served in order and the last one stays.
        `body` is None (empty), bytes, or JSON data. With `pause_s` it is sent in 16-byte pieces with that long a sleep
        between them. A `Content-Length` in `headers` is sent in place of the body's own."""
        with self._lock:
            self._replies.setdefault((method.upper(), path), []).append(
                _Reply(status, body, dict(headers or {}), pause_s))

    def _take(self, method: str, path: str, query: str, sent: Any) -> _Reply:
        with self._lock:
            queue = self._replies.get((method, path))
            if queue:
                return queue.pop(0) if len(queue) > 1 else queue[0]
            found = self._store(method, path, dict(parse_qsl(query)), sent)
            return found or _Reply(404, {"message": "no scripted reply"}, {})

    def _store(self, method: str, path: str, query: dict[str, str], sent: Any) -> _Reply | None:
        """The served project's reply from the store (called under the lock), or None."""
        if self._served is None:
            return None
        project, user_id, project_id = self._served
        if (method, path) == ("GET", "/api/v4/user"):
            return _Reply(200, {"id": user_id}, {})
        root = f"/api/v4/projects/{quote(project, safe='')}/merge_requests"
        if path[: len(root)].lower() != root.lower():
            return None
        rest = path[len(root):].split("/")[1:]
        if not rest:
            if method == "GET":
                return _Reply(200, [self._view(mr) for mr in self.mrs
                                    if all(mr[key] == query[key] for key in
                                           ("state", "source_branch", "target_branch") if key in query)], {})
            return self._create(sent, user_id, project_id) if method == "POST" else None
        mr = next((mr for mr in self.mrs if str(mr["iid"]) == rest[0]), None)
        if mr is None:
            return None
        if rest[1:] == ["notes"] and method == "POST":
            mr["notes"].append(sent["body"])
            return _Reply(201, {"id": len(mr["notes"]), "body": sent["body"]}, {})
        if rest[1:] or method not in ("GET", "PUT"):
            return None
        if method == "PUT":
            mr.update(sent)
            if "title" in sent:
                mr["draft"] = sent["title"].startswith("Draft:")
        return _Reply(200, self._view(mr), {})

    def _create(self, sent: dict[str, Any], user_id: int, project_id: int) -> _Reply:
        pair = (sent["source_branch"], sent["target_branch"])
        if any(mr["state"] == "opened" and (mr["source_branch"], mr["target_branch"]) == pair for mr in self.mrs):
            return _Reply(409, {"message": ["Another open merge request already exists for this source branch"]}, {})
        iid = len(self.mrs) + 1
        self.mrs.append({**sent, "id": 1000 + iid, "iid": iid, "project_id": project_id, "state": "opened",
                         "draft": sent["title"].startswith("Draft:"), "source_project_id": project_id,
                         "target_project_id": project_id, "author": {"id": user_id}, "sha": "a" * 40,
                         "has_conflicts": False, "notes": [],
                         "web_url": f"https://elsewhere.invalid/other/-/merge_requests/{iid}"})
        return _Reply(201, self._view(self.mrs[-1]), {})

    @staticmethod
    def _view(mr: dict[str, Any]) -> dict[str, Any]:
        """A store entry as a reply: an entry that sets `detailed_merge_status` itself keeps it."""
        return {"detailed_merge_status": "draft_status" if mr["draft"] else "mergeable", **mr}

    def __enter__(self) -> "FakeGitLab":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # silence the test output
                return

            def _serve(self) -> None:
                path, _, query = self.path.partition("?")
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                payload = json.loads(sent) if sent else None
                with fake._lock:
                    fake._requests.append({"method": self.command, "path": path, "query": query,
                                           "token": "PRIVATE-TOKEN" in self.headers, "body": payload})
                scripted = fake._take(self.command, path, query, payload)
                body = scripted.body
                if body is None:
                    data = b""
                else:
                    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(scripted.status)
                for name, value in scripted.headers.items():
                    self.send_header(name, value)
                if "Content-Length" not in scripted.headers:
                    self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if scripted.status != 304:  # a 304 has no body
                    self._write(data, scripted.pause_s)

            def _write(self, data: bytes, pause_s: float) -> None:
                size = 16 if pause_s else max(len(data), 1)
                try:
                    for start in range(0, len(data), size):
                        if start:
                            time.sleep(pause_s)
                        self.wfile.write(data[start:start + size])
                except OSError:  # the client stopped reading, as it may at its size or time limit
                    pass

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
