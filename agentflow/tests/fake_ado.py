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
import os
import subprocess
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs, unquote

SENTINEL = "SENTINELpat0123456789abcdefghij"  # 20 to 256 ASCII letters and digits, like a real PAT
BODY_MAX = 1024 * 1024
REPO_ID = "6f1c0d6e-0b7a-4d8e-9a3b-2c1f5e7d9a10"  # the repository id `repos` reports
USER_ID = "3b2a1c0d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"  # the authenticated user: the author of what the runner posts
OTHER_USER = (
    "9d8c7b6a-5f4e-4d3c-8b2a-1f0e9d8c7b6a"  # someone else, for a test of a PR or a thread that is not the runner's
)
GIT_PREFIX = "/contoso/Fabrikam/_git/repo/"  # where `FakeAdo.serve_git` serves its repository
DESCRIPTION_UNITS = 4000 # Azure's limit on a pull request description, in UTF-16 code units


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


def _units(text: str) -> int:
    """UTF-16 code units, counted here on purpose (not through `pr_fit`): the fake must judge a description by what
    Azure counts, so a wrong cut in the engine cannot also be wrong in the fake."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


class ReposState:
    """The stateful Azure Repos routes of `FakeAdo.repos` (issue-157, slice A3): one repository, its pull requests and
    their threads, as the real service answers the calls the forge makes. `prs` is by pull request id and `threads`
    by pull request id, each a list in creation order."""

    def __init__(self, org: str, project: str, name: str, head: Callable[[str], str]) -> None:
        self.org, self.project, self.name, self.head = org, project, name, head
        self.prs: dict[int, dict[str, Any]] = {}
        self.threads: dict[int, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def handle(self, method: str, path: str, query: str, text: str) -> _Reply | None:
        """The reply for one request, or None when no route here matches (the fake then answers 404)."""
        parts = [unquote(part) for part in path.split("/")]
        if len(parts) < 3 or parts[0] != "" or parts[1] != self.org:
            return None
        if parts[2:] == ["_apis", "connectionData"] and method == "GET":
            return _Reply(200, {"authenticatedUser": {"id": USER_ID}})
        if len(parts) < 5 or parts[2] != self.project or parts[3] != "_apis" or parts[4] != "git":
            return None
        route = parts[5:]
        if len(route) < 2 or route[0] != "repositories":
            return None
        with self._lock:
            if route[1] == self.name or route[1] == REPO_ID:
                if len(route) == 2:
                    return _Reply(200, {"id": REPO_ID, "name": self.name}) if method == "GET" else None
                if route[1] == REPO_ID and route[2] == "pullrequests":
                    return self._pulls(method, route[3:], parse_qs(query), text)
            return None

    def _body(self, text: str) -> dict[str, Any] | None:
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _pulls(self, method: str, rest: list[str], query: dict[str, list[str]], text: str) -> _Reply | None:
        if not rest:
            if method == "POST":
                return self._create(text)
            if method == "GET":
                return self._search(query)
            return None
        if not rest[0].isdigit() or int(rest[0]) not in self.prs:
            return _Reply(404, {"message": "no such pull request"})
        pr_id = int(rest[0])
        if len(rest) == 1:
            if method == "GET":
                return _Reply(200, self.prs[pr_id])
            if method == "PATCH":
                return self._patch(pr_id, text)
            return None
        if rest[1] == "threads":
            if len(rest) == 2 and method == "GET":
                return _Reply(200, {"value": self.threads.get(pr_id, [])})
            if len(rest) == 2 and method == "POST":
                return self._thread(pr_id, text)
            if len(rest) == 5 and rest[3] == "comments" and method == "PATCH":
                return self._comment(pr_id, rest[2], rest[4], text)
        return None

    def _create(self, text: str) -> _Reply:
        sent = self._body(text)
        if sent is None:
            return _Reply(400, {"message": "not JSON"})
        description = sent.get("description") or ""
        if not isinstance(description, str) or _units(description) > DESCRIPTION_UNITS:
            return _Reply(400, {"message": "the description is too long"})
        refs = (sent.get("sourceRefName"), sent.get("targetRefName"))
        if any(
            pr["status"] == "active" and (pr["sourceRefName"], pr["targetRefName"]) == refs for pr in self.prs.values()
        ):
            return _Reply(409, {"message": "an active pull request exists for these branches"})
        pr_id = len(self.prs) + 1
        branch = str(refs[0] or "").removeprefix("refs/heads/")
        self.prs[pr_id] = {
            "pullRequestId": pr_id,
            "status": "active",
            "isDraft": bool(sent.get("isDraft")),
            "title": sent.get("title", ""),
            "description": description,
            "sourceRefName": refs[0],
            "targetRefName": refs[1],
            "lastMergeSourceCommit": {"commitId": self.head(branch)},
            "mergeStatus": "succeeded",
            "createdBy": {"id": USER_ID},
            "workItemRefs": sent.get("workItemRefs", []),
        }
        return _Reply(201, self.prs[pr_id])

    def _search(self, query: dict[str, list[str]]) -> _Reply:
        want = {key: values[0] for key, values in query.items() if key.startswith("searchCriteria.") and values}
        status = want.get("searchCriteria.status", "active")
        found = [
            pr
            for pr in self.prs.values()
            if want.get("searchCriteria.sourceRefName", pr["sourceRefName"]) == pr["sourceRefName"]
            and want.get("searchCriteria.targetRefName", pr["targetRefName"]) == pr["targetRefName"]
            and status in ("all", pr["status"])
        ]
        return _Reply(200, {"value": found, "count": len(found)})

    def _patch(self, pr_id: int, text: str) -> _Reply:
        sent = self._body(text)
        if sent is None:
            return _Reply(400, {"message": "not JSON"})
        description = sent.get("description")
        if description is not None and (not isinstance(description, str) or _units(description) > DESCRIPTION_UNITS):
            return _Reply(400, {"message": "the description is too long"})
        for key in ("description", "isDraft", "title"):
            if key in sent:
                self.prs[pr_id][key] = sent[key]
        return _Reply(200, self.prs[pr_id])

    def _thread(self, pr_id: int, text: str) -> _Reply:
        sent = self._body(text)
        if sent is None:
            return _Reply(400, {"message": "not JSON"})
        threads = self.threads.setdefault(pr_id, [])
        comments = [
            {
                "id": number,
                "parentCommentId": 0,
                "commentType": 1,
                "content": item.get("content", "") if isinstance(item, dict) else "",
                "author": {"id": USER_ID},
            }
            for number, item in enumerate(sent.get("comments") or [], start=1)
        ]
        thread = {
            "id": 10 + len(threads),
            "status": sent.get("status", "active"),
            "properties": sent.get("properties", {}),
            "comments": comments,
        }
        threads.append(thread)
        return _Reply(200, thread)

    def _comment(self, pr_id: int, thread_id: str, comment_id: str, text: str) -> _Reply:
        sent = self._body(text)
        if sent is None:
            return _Reply(400, {"message": "not JSON"})
        for thread in self.threads.get(pr_id, []):
            if str(thread["id"]) == thread_id:
                for comment in thread["comments"]:
                    if str(comment["id"]) == comment_id:
                        comment["content"] = sent.get("content", comment["content"])
                        return _Reply(200, comment)
        return _Reply(404, {"message": "no such comment"})


class FakeAdo:
    def __init__(self) -> None:
        self._replies: dict[tuple[str, str], list[_Reply]] = {}
        self._once: dict[tuple[str, str], list[_Reply]] = {}
        self._state: ReposState | None = None
        self._git: tuple[Path, str | None] | None = None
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

    def once(self, method: str, path: str, status: int, body: object = None) -> None:
        """Script a reply served exactly once for `(method, path)`; after it the path falls through to the state."""
        with self._lock:
            self._once.setdefault((method.upper(), path), []).append(_Reply(status, body))

    def repos(
        self,
        org: str = "contoso",
        project: str = "Fabrikam",
        name: str = "repo",
        *,
        head: Callable[[str], str] = lambda branch: "a" * 40,
    ) -> ReposState:
        """Install the stateful Azure Repos routes for `<org>/<project>`'s repository `name`. They answer only what no
        scripted reply (`reply`, then `once`) matches. `head(branch)` is the commit a new pull request's source is at."""
        self._state = ReposState(org, project, name, head)
        return self._state

    def serve_git(self, bare: Path, *, auth: str | None) -> str:
        """Serve the bare repository `bare` over smart HTTP at `/contoso/Fabrikam/_git/repo/` (`git http-backend` as a
        CGI, receive-pack on). With `auth`, a request whose `Authorization` header is not exactly it gets a 401 with no
        body. Returns the remote URL. Requests are recorded like the REST ones."""
        self._git = (Path(bare), auth)
        return f"http://127.0.0.1:{self.port}/contoso/Fabrikam/_git/repo"

    def _take(self, method: str, path: str) -> _Reply | None:
        with self._lock:
            queue = self._replies.get((method, path))
            if queue:
                return queue.pop(0) if len(queue) > 1 else queue[0]
            queue = self._once.get((method, path))
            if queue:
                return queue.pop(0)
            return None

    def _record(self, request: dict[str, Any]) -> None:
        with self._lock:
            self._requests.append(request)

    def __enter__(self) -> "FakeAdo":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # silence the test output
                return

            def _chunked(self) -> bytes:
                data = b""
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        while self.rfile.readline().strip():  # the trailers, up to the blank line
                            pass
                        return data
                    data += self.rfile.read(size)
                    self.rfile.readline()

            def _git(self, rest: str, query: str, raw: bytes) -> None:
                """One smart-HTTP request, answered by `git http-backend` run as a CGI (never by a REST route)."""
                assert fake._git is not None
                bare, auth = fake._git
                if auth is not None and self.headers.get("Authorization") != auth:
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                cgi = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
                cgi.update(
                    GIT_PROJECT_ROOT=str(bare.parent),
                    GIT_HTTP_EXPORT_ALL="1",
                    REMOTE_USER="agentflow",
                    REQUEST_METHOD=self.command,
                    PATH_INFO=f"/{bare.name}/{rest}",
                    QUERY_STRING=query,
                    CONTENT_TYPE=self.headers.get("Content-Type", ""),
                    CONTENT_LENGTH=str(len(raw)),
                    HTTP_CONTENT_ENCODING=self.headers.get("Content-Encoding", ""),
                    GIT_CONFIG_NOSYSTEM="1",
                )
                done = subprocess.run(["git", "http-backend"], input=raw, env=cgi, capture_output=True)
                head, _, body = done.stdout.partition(b"\r\n\r\n")
                status, headers = 200, []
                for line in head.decode("utf-8", "replace").splitlines():
                    name, _, value = line.partition(":")
                    if name.lower() == "status":
                        status = int(value.split()[0])
                    elif name:
                        headers.append((name, value.strip()))
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _serve(self) -> None:
                path, _, query = self.path.partition("?")
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    raw = self._chunked()
                else:
                    length = min(int(self.headers.get("Content-Length") or 0), BODY_MAX)
                    raw = self.rfile.read(length) if length else b""
                text = raw.decode("utf-8", "replace")
                request = {
                    "method": self.command,
                    "path": path,
                    "query": query,
                    "body": text,
                    "auth": "authorization" in {name.lower() for name in self.headers.keys()},
                    "headers": {name.lower(): value for name, value in self.headers.items()},
                }
                fake._record(request)
                if fake._git is not None and path.startswith(GIT_PREFIX):
                    self._git(path[len(GIT_PREFIX) :], query, raw)
                    return
                scripted = fake._take(self.command, path)
                if scripted is None and fake._state is not None:
                    scripted = fake._state.handle(self.command, path, query, text)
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
