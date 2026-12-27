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
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qs, unquote

SENTINEL = "SENTINELpat0123456789abcdefghij"  # 20 to 256 ASCII letters and digits, like a real PAT
AZ_SENTINEL = "SENTINELaz1head.SENTINELaz1body.SENTINELaz1sig"  # an Entra token's shape (three base64url parts)
AZ_SENTINEL2 = "SENTINELaz2head.SENTINELaz2body.SENTINELaz2sig"  # a second one, for a refresh
BODY_MAX = 1024 * 1024
REPO_ID = "6f1c0d6e-0b7a-4d8e-9a3b-2c1f5e7d9a10"  # the repository id `repos` reports
USER_ID = "3b2a1c0d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"  # the authenticated user: the author of what the runner posts
OTHER_USER = (
    "9d8c7b6a-5f4e-4d3c-8b2a-1f0e9d8c7b6a"  # someone else, for a test of a PR or a thread that is not the runner's
)
DISPLAY_NAME = "Dana Lee"  # the authenticated user's `providerDisplayName`: the author of the runner's Boards comments
PROJECT_ID = "5e2d4a7c-8b1f-4c3d-9e6a-7f0b1c2d3e4f"  # the project's id, which the repository `GET` reports
GIT_PREFIX = "/contoso/Fabrikam/_git/repo/"  # where `FakeAdo.serve_git` serves its repository
DESCRIPTION_UNITS = 4000 # Azure's limit on a pull request description, in UTF-16 code units
BUILD_FIRST = 1000  # the id of the first build a requeue or a publish starts
PR_HEAD: Any = object()  # `add_build`'s default `parameters`: the ones Azure Pipelines writes for the pull request's head
# The policy type ids are written out here on purpose (not read from the engine), so a wrong id in the engine fails.
_POLICY_TYPES = {
    "build": ("0609b952-1397-4640-95ec-e00a01b2c241", "Build"),
    "status": ("cbdc66da-9728-4af8-aada-9a5a32e4a226", "Status"),
    "reviewer": ("fa4e907d-c16b-4a4c-9dfa-4906e5d171dd", "Minimum number of reviewers"),
    "strategy": ("fa4e907d-c16b-4a4c-9dfa-4916e5d171ab", "Require a merge strategy"),
}
_START_STATUS = {"build": "queued", "strategy": "approved"}  # a new evaluation's status, `running` for any other kind
COMPLETION_ENDS = ("completed", "conflicts", "rejectedByPolicy", "failure")  # what `script_completion`'s `end` takes


def env(fake: "FakeAdo") -> dict[str, str]:
    """The environment that makes `ado_http` talk to `fake`: its test seam, and the switch that allows the seam."""
    return {"AGENTFLOW_ADO_BASE": fake.url, "AGENTFLOW_TESTING": "1"}


def leaks(*values: object) -> bool:
    """True when any value's text holds a sentinel token (a PAT or an Entra token), or its base64 form (alone or in a
    Basic header)."""
    forms = []
    for secret in (SENTINEL, f":{SENTINEL}", AZ_SENTINEL, f":{AZ_SENTINEL}", AZ_SENTINEL2, f":{AZ_SENTINEL2}"):
        forms.append(secret)
        forms.append(base64.b64encode(secret.encode()).decode("ascii").rstrip("="))
    return any(form in str(value) for value in values for form in forms)


@dataclass
class _Reply:
    status: int
    body: object
    headers: dict[str, str] = field(default_factory=dict)


def _connection_data(query: str) -> _Reply:
    """`GET _apis/connectionData`: Azure DevOps serves it only as a preview, so plain `api-version=7.1` is a 400 (#186)."""
    if parse_qs(query).get("api-version") != ["7.1-preview.1"]:
        return _Reply(400, {"message": "the requested version is not supported for connectionData"})
    return _Reply(200, {"authenticatedUser": {"id": USER_ID, "providerDisplayName": DISPLAY_NAME}})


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
        self.policies: list[dict[str, Any]] = []  # the branch policies, in the order `add_policy` was called
        self.builds: dict[int, dict[str, Any]] = {}  # by build id
        self.statuses: dict[int, list[dict[str, Any]]] = {}  # the posted pull request statuses, by pull request id
        self.commit_statuses: dict[str, list[dict[str, Any]]] = {}  # the statuses posted on a commit, by its sha
        self.timelines: dict[int, list[dict[str, Any]]] = {}  # a build's timeline records, by build id
        self.logs: dict[tuple[int, int], list[str]] = {}  # a build's log lines, by (build id, log id)
        self._evals: dict[int, list[dict[str, Any]]] = {}  # each pull request's evaluations, one per policy
        self._seen: dict[int, str] = {}  # the head each pull request was last seen at
        self._live: set[int] = set()  # pull requests made by POST: their head is read from `head` at each GET
        self._refusals: dict[str, list[int]] = {}
        self.completions: list[dict[str, Any]] = []  # each completion `PATCH` body, as sent, refused or not
        self.publish_rebuilds = False  # publishing starts every build policy's build again
        self.publish_expires = False  # publishing marks each build evaluation expired and starts nothing
        self._scripts: dict[int, dict[str, Any]] = {}  # the next completion of a pull request, from `script_completion`
        self._cancels: dict[int, int] = {}  # a scripted HTTP status for the next cancel of a pull request
        self._pending: dict[int, dict[str, Any]] = {}  # completions the service has accepted and not yet ended
        self._next_build = BUILD_FIRST
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ policies, for a test to script

    def add_policy(
        self,
        name: str = "ci",
        *,
        kind: str = "build",
        definition: int = 7,
        blocking: bool = True,
        results: Sequence[str] = ("succeeded",),
        process: int = 2,
        yaml: str = "azure-pipelines.yml",
        repository: str = REPO_ID,
        branch: str = "main",
        enabled: bool = True,
        settings: dict[str, Any] | None = None,
    ) -> str:
        """Register a branch policy (`kind`: `build`, `status`, `reviewer` or `strategy`) and return its evaluation id
        prefix; a pull request's evaluation of it is `evaluation_id(prefix, pr_id)`. A build policy's builds end with
        `results` in turn (the last one repeats). `process` and `yaml` are what its build definition would say;
        `repository`, `branch` and `enabled` are what its configuration's scope and switch say (the configurations
        list), and `settings` is merged into that configuration's `settings`."""
        if kind not in _POLICY_TYPES:
            raise ValueError(f"unknown policy kind {kind!r}")
        with self._lock:
            prefix = f"{len(self.policies) + 1:08x}"
            self.policies.append(
                {
                    "prefix": prefix,
                    "name": name,
                    "kind": kind,
                    "definition": definition,
                    "blocking": blocking,
                    "results": list(results) or ["succeeded"],
                    "process": process,
                    "yaml": yaml,
                    "repository": repository,
                    "branch": branch,
                    "enabled": enabled,
                    "settings": dict(settings or {}),
                }
            )
        return prefix

    @staticmethod
    def evaluation_id(prefix: str, pr_id: int) -> str:
        return f"{prefix}-0000-4000-8000-{pr_id:012x}"

    def evaluate(self, prefix: str, pr_id: int, status: str, *, expired: bool = False) -> None:
        """Set the `status` of the pull request's evaluation of the policy `prefix` (a reviewer's approval, a status
        policy that rejects). With `expired` its row carries `context.isExpired: true` until the next requeue."""
        with self._lock:
            wanted = self.evaluation_id(prefix, pr_id)
            for evaluation in self._evaluations_of(pr_id):
                if evaluation["id"] == wanted:
                    evaluation["status"] = status
                    evaluation["expired"] = expired
                    return
        raise ValueError(f"no evaluation {wanted}")

    def script_completion(
        self,
        pr_id: int,
        *,
        reads: int = 1,
        end: str | None = "completed",
        refuse: int | None = None,
        cancel: int | None = None,
    ) -> None:
        """Script the pull request's next completion `PATCH`: with `refuse` it answers that HTTP status; otherwise the
        pull request stays `active` with `mergeStatus: "queued"` for `reads` GETs, and the next GET applies `end`
        (`completed`: the status becomes `completed`; `conflicts`, `rejectedByPolicy` or `failure`: the `mergeStatus`
        is set and the pull request stays `active`; None: it stays queued). The scripted values apply to one
        completion. `cancel` makes the next cancel `PATCH` answer that HTTP status (otherwise 200 and `notSet`)."""
        if end is not None and end not in COMPLETION_ENDS:
            raise ValueError(f"unknown completion end {end!r}")
        with self._lock:
            self._scripts[pr_id] = {"reads": reads, "end": end, "refuse": refuse}
            if cancel is not None:
                self._cancels[pr_id] = cancel

    def refuse(self, evaluation: str, *statuses: int) -> None:
        """The next requeues of `evaluation` (its full id, or its policy's prefix) answer `statuses` in turn; `0` drops
        the connection."""
        with self._lock:
            self._refusals.setdefault(evaluation, []).extend(statuses)

    def post_status(self, pr_id: int, genre: str, name: str, state: str, target: str = "") -> None:
        """Post a pull request status, as a service that is not Azure Pipelines does."""
        with self._lock:
            rows = self.statuses.setdefault(pr_id, [])
            total = sum(len(items) for items in self.statuses.values())
            rows.append(
                {
                    "id": total + 1,
                    "state": state,
                    "context": {"genre": genre, "name": name},
                    "targetUrl": target,
                }
            )

    def add_build(
        self,
        pr_id: int,
        *,
        definition: int = 7,
        result: str | None = "succeeded",
        parameters: object = PR_HEAD,
        name: str = "pipeline",
    ) -> int:
        """Add a build of the pull request's merge branch and return its id. With a `result` it is `completed`, with
        None it is `inProgress`. `parameters` is stored as given (any value, a hostile one included); the default names
        the pull request's head, as Azure Pipelines does, and None leaves the key out."""
        with self._lock:
            number = self._next_build
            self._next_build += 1
            build: dict[str, Any] = {
                "id": number,
                "status": "completed" if result is not None else "inProgress",
                "definition": {"id": definition, "name": name},
                "sourceBranch": f"refs/pull/{pr_id}/merge",
            }
            if result is not None:
                build["result"] = result
            if parameters is PR_HEAD:
                parameters = json.dumps({"system.pullRequest.sourceCommitId": self._head_of(pr_id)})
            if parameters is not None:
                build["parameters"] = parameters
            self.builds[number] = build
            return number

    def timeline(self, build_id: int, records: list[dict[str, Any]]) -> None:
        """Script the timeline records `GET build/builds/<id>/timeline` answers."""
        with self._lock:
            self.timelines[build_id] = records

    def log(self, build_id: int, log_id: int, lines: list[str]) -> None:
        """Script one build log; its route honours `startLine` and `endLine` (1-based, inclusive)."""
        with self._lock:
            self.logs[(build_id, log_id)] = lines

    def commit_status(self, sha: str, genre: str, name: str, state: str, target: str = "") -> None:
        """Post a status on a commit (not on a pull request), as a service that is not Azure Pipelines does."""
        with self._lock:
            rows = self.commit_statuses.setdefault(sha, [])
            total = sum(len(items) for items in self.commit_statuses.values())
            rows.append(
                {"id": total + 1, "state": state, "context": {"genre": genre, "name": name}, "targetUrl": target}
            )

    def handle(self, method: str, path: str, query: str, text: str) -> _Reply | None:
        """The reply for one request, or None when no route here matches (the fake then answers 404)."""
        parts = [unquote(part) for part in path.split("/")]
        if len(parts) < 3 or parts[0] != "" or parts[1] != self.org:
            return None
        if parts[2:] == ["_apis", "connectionData"] and method == "GET":
            return _connection_data(query)
        if len(parts) < 5 or parts[2] != self.project or parts[3] != "_apis":
            return None
        with self._lock:
            if parts[4] == "git":
                return self._git_route(method, parts[5:], query, text)
            if parts[4] == "policy":
                return self._policy_route(method, parts[5:], parse_qs(query))
            if parts[4] == "build":
                return self._build_route(method, parts[5:], parse_qs(query))
            return None

    def _git_route(self, method: str, route: list[str], query: str, text: str) -> _Reply | None:
        if len(route) < 2 or route[0] != "repositories":
            return None
        if route[1] == self.name or route[1] == REPO_ID:
            if len(route) == 2:
                if method != "GET":
                    return None
                reply = {"id": REPO_ID, "name": self.name, "project": {"id": PROJECT_ID, "name": self.project}}
                return _Reply(200, reply)
            if route[1] == REPO_ID and route[2] == "pullrequests":
                return self._pulls(method, route[3:], parse_qs(query), text)
            if route[1] == REPO_ID and route[2] == "commits" and route[4:] == ["statuses"] and method == "GET":
                rows = self.commit_statuses.get(route[3], [])  # the statuses of that commit, by its own sha
                return _Reply(200, {"value": rows, "count": len(rows)})
        return None

    # ------------------------------------------------------------------ policy evaluations and builds

    def _head_of(self, pr_id: int) -> str:
        """The pull request's source commit now. A pull request made by POST follows `head(branch)`; one a test put in
        `prs` keeps what its `lastMergeSourceCommit` says."""
        pr = self.prs[pr_id]
        if pr_id in self._live:
            branch = str(pr.get("sourceRefName") or "").removeprefix("refs/heads/")
            pr["lastMergeSourceCommit"] = {"commitId": self.head(branch)}
        commit = pr.get("lastMergeSourceCommit")
        sha = commit.get("commitId") if isinstance(commit, dict) else None
        return sha if isinstance(sha, str) else ""

    def _evaluations_of(self, pr_id: int) -> list[dict[str, Any]]:
        """The pull request's evaluations, made on first use from the policies there are then: a build policy of a draft
        is `queued` with no build, one of a published pull request starts its build."""
        if pr_id not in self._evals:
            head = self._head_of(pr_id)
            self._seen.setdefault(pr_id, head)
            evaluations = [
                {
                    "id": self.evaluation_id(policy["prefix"], pr_id),
                    "pr": pr_id,
                    "policy": policy,
                    "status": _START_STATUS.get(policy["kind"], "running"),
                    "build": None,
                    "head": None,
                    "shown": False,
                    "used": 0,
                    "expired": False,
                }
                for policy in self.policies
            ]
            self._evals[pr_id] = evaluations
            if not self.prs[pr_id].get("isDraft"):
                self._publish(evaluations, head)
        return self._evals[pr_id]

    def _start(self, evaluation: dict[str, Any], head: str) -> None:
        """Start a build of the evaluation's policy for `head`: it stays `inProgress` until the evaluation is read twice."""
        number = self._next_build
        self._next_build += 1
        policy = evaluation["policy"]
        self.builds[number] = {
            "id": number,
            "status": "inProgress",
            "definition": {"id": policy["definition"], "name": policy["name"]},
            "sourceBranch": f"refs/pull/{evaluation['pr']}/merge",
            "parameters": json.dumps({"system.pullRequest.sourceCommitId": head}),
        }
        evaluation.update(status="running", build=number, head=head, shown=False, expired=False)

    def _publish(self, evaluations: list[dict[str, Any]], head: str) -> None:
        """A published pull request builds each build policy whose build is not for `head`."""
        for evaluation in evaluations:
            if evaluation["policy"]["kind"] == "build" and (evaluation["build"] is None or evaluation["head"] != head):
                self._start(evaluation, head)

    def _sync(self, pr_id: int) -> list[dict[str, Any]]:
        """Bring the pull request's evaluations up to its head: a head that moved while it is published starts builds."""
        evaluations = self._evaluations_of(pr_id)
        head = self._head_of(pr_id)
        if head != self._seen.setdefault(pr_id, head):
            self._seen[pr_id] = head
            if not self.prs[pr_id].get("isDraft"):
                self._publish(evaluations, head)
        return evaluations

    def _advance(self, evaluation: dict[str, Any]) -> None:
        """A running build is shown running once, then it ends with the policy's next scripted result."""
        if evaluation["status"] != "running" or evaluation["build"] is None:
            return
        if not evaluation["shown"]:
            evaluation["shown"] = True
            return
        results = evaluation["policy"]["results"]
        result = results[min(evaluation["used"], len(results) - 1)]
        evaluation["used"] += 1
        self.builds[evaluation["build"]].update(status="completed", result=result)
        evaluation["status"] = "approved" if result == "succeeded" else "rejected"

    def _row(self, evaluation: dict[str, Any], head: str) -> dict[str, Any]:
        policy = evaluation["policy"]
        type_id, type_name = _POLICY_TYPES[policy["kind"]]
        context: dict[str, Any] = {}
        if policy["kind"] == "build":
            context["buildDefinitionId"] = policy["definition"]
            if evaluation["build"] is not None:
                context["buildId"] = evaluation["build"]
                if evaluation["head"] != head:
                    context["buildIsNotCurrent"] = True
        if evaluation["expired"]:
            context["isExpired"] = True
        return {
            "evaluationId": evaluation["id"],
            "status": evaluation["status"],
            "configuration": {
                "type": {"id": type_id, "displayName": type_name},
                "isBlocking": policy["blocking"],
                "settings": {"displayName": policy["name"], "buildDefinitionId": policy["definition"]},
            },
            "context": context,
        }

    def _policy_route(self, method: str, route: list[str], query: dict[str, list[str]]) -> _Reply | None:
        if route == ["configurations"] and method == "GET":
            rows = [self._configuration(policy) for policy in self.policies]
            return _Reply(200, {"value": rows, "count": len(rows)})
        if route == ["evaluations"] and method == "GET":
            artifact = (query.get("artifactId") or [""])[0]
            prefix = f"vstfs:///CodeReview/CodeReviewId/{PROJECT_ID}/"
            tail = artifact[len(prefix) :] if artifact.startswith(prefix) else ""
            if not tail.isdigit() or int(tail) not in self.prs:
                return _Reply(200, {"value": [], "count": 0})
            pr_id = int(tail)
            evaluations = self._sync(pr_id)
            for evaluation in evaluations:
                self._advance(evaluation)
            head = self._head_of(pr_id)
            rows = [self._row(evaluation, head) for evaluation in evaluations]
            return _Reply(200, {"value": rows, "count": len(rows)})
        if len(route) == 2 and route[0] == "evaluations" and method == "PATCH":
            return self._requeue(route[1])
        return None

    def _configuration(self, policy: dict[str, Any]) -> dict[str, Any]:
        """One branch policy as the configurations list gives it: its type, switch and scope."""
        type_id, type_name = _POLICY_TYPES[policy["kind"]]
        return {
            "id": int(policy["prefix"], 16),
            "type": {"id": type_id, "displayName": type_name},
            "isEnabled": policy["enabled"],
            "isBlocking": policy["blocking"],
            "settings": {
                "displayName": policy["name"],
                "buildDefinitionId": policy["definition"],
                "scope": [{"repositoryId": policy["repository"], "refName": f"refs/heads/{policy['branch']}",
                           "matchKind": "exact"}],
                **policy["settings"],
            },
        }

    def _definition(self, definition_id: int) -> _Reply:
        """A build definition as the definitions route gives it, from the build policy that names it."""
        for policy in self.policies:
            if policy["kind"] == "build" and policy["definition"] == definition_id:
                return _Reply(200, {"id": definition_id, "name": policy["name"],
                                    "process": {"type": policy["process"], "yamlFilename": policy["yaml"]}})
        return _Reply(404, {"message": "no such definition"})

    def _requeue(self, evaluation_id: str) -> _Reply:
        for key in (evaluation_id, evaluation_id[:8]):
            if self._refusals.get(key):
                status = self._refusals[key].pop(0)
                return _Reply(status, None if status == 0 else {"message": "the build was not queued"})
        for pr_id in self._evals:
            for evaluation in self._evals[pr_id]:
                if evaluation["id"] != evaluation_id:
                    continue
                if evaluation["policy"]["kind"] != "build":
                    return _Reply(400, {"message": "only a build can be queued again"})
                head = self._head_of(pr_id)
                self._start(evaluation, head)
                return _Reply(200, self._row(evaluation, head))
        return _Reply(404, {"message": "no such evaluation"})

    def _build_route(self, method: str, route: list[str], query: dict[str, list[str]]) -> _Reply | None:
        if method == "GET" and len(route) == 2 and route[0] == "definitions" and route[1].isdigit():
            return self._definition(int(route[1]))
        if method != "GET" or not route or route[0] != "builds":
            return None
        if len(route) == 1:  # the list: the builds of one branch, newest first, `$top` of them
            branch = (query.get("branchName") or [""])[0]
            top = (query.get("$top") or ["1000"])[0]
            found = [b for _, b in sorted(self.builds.items(), reverse=True) if b.get("sourceBranch") == branch]
            found = found[: int(top) if top.isdigit() else 1000]
            return _Reply(200, {"value": found, "count": len(found)})
        if not route[1].isdigit() or int(route[1]) not in self.builds:
            return _Reply(404, {"message": "no such build"})
        number = int(route[1])
        if len(route) == 2:
            return _Reply(200, self.builds[number])
        if route[2:] == ["timeline"]:
            records = self.timelines.get(number)
            return _Reply(200, {"records": records}) if records is not None else _Reply(404, {"message": "no timeline"})
        if len(route) == 4 and route[2] == "logs" and route[3].isdigit() and (number, int(route[3])) in self.logs:
            lines = self.logs[(number, int(route[3]))]
            start = (query.get("startLine") or ["1"])[0]
            end = (query.get("endLine") or [str(len(lines))])[0]
            first = max(int(start), 1) if start.isdigit() else 1
            last = int(end) if end.isdigit() else len(lines)
            chosen = lines[first - 1 : last]
            return _Reply(200, {"count": len(chosen), "value": chosen})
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
                self._sync(pr_id)  # reads the head now, and a published pull request builds a head that moved
                self._tick(pr_id)  # an accepted completion is one read nearer to ending
                return _Reply(200, self.prs[pr_id])
            if method == "PATCH":
                return self._patch(pr_id, text)
            return None
        if rest[1] == "statuses" and len(rest) == 2 and method == "GET":
            rows = self.statuses.get(pr_id, [])
            return _Reply(200, {"value": rows, "count": len(rows)})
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
        self._live.add(pr_id)
        self._evaluations_of(pr_id)  # the policies of the moment evaluate the new pull request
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
        if status == "completed":
            found.reverse()  # the completed ones come newest first, so `$top` keeps the latest
        top = (query.get("$top") or [""])[0]
        if top.isdigit():
            found = found[: int(top)]
        return _Reply(200, {"value": found, "count": len(found)})

    def _tick(self, pr_id: int) -> None:
        """A read of a pull request with an accepted completion: the completion is queued for its scripted number of
        reads, then it ends as scripted (`end` None never ends)."""
        pending = self._pending.get(pr_id)
        if pending is None:
            return
        if pending["reads"] > 0:
            pending["reads"] -= 1
            return
        end = pending["end"]
        if end is None:
            return
        del self._pending[pr_id]
        if end == "completed":
            self.prs[pr_id].update(status="completed", mergeStatus="succeeded")
        else:
            self.prs[pr_id]["mergeStatus"] = end

    def _blocked(self, pr_id: int) -> bool:
        """True when a blocking policy's evaluation is neither approved nor not applicable."""
        return any(
            evaluation["policy"]["blocking"] and evaluation["status"] not in ("approved", "notApplicable")
            for evaluation in self._sync(pr_id)
        )

    def _complete(self, pr_id: int, sent: dict[str, Any]) -> _Reply:
        """A completion `PATCH`. With no script: a head that is not the pull request's is 409, a blocking policy that
        is not approved is 400, and otherwise the completion is accepted and ends after one read."""
        self.completions.append(sent)
        script = self._scripts.pop(pr_id, None)
        if script is not None and script["refuse"] is not None:
            status = script["refuse"]
            return _Reply(status, None if status == 0 else {"message": "the completion was refused"})
        if script is None:
            commit = sent.get("lastMergeSourceCommit")
            sha = commit.get("commitId") if isinstance(commit, dict) else None
            if not isinstance(sha, str) or sha.lower() != self._head_of(pr_id).lower():
                return _Reply(409, {"message": "the source branch moved since the completion was asked for"})
            if self._blocked(pr_id):
                return _Reply(400, {"message": "a blocking policy has not passed"})
            script = {"reads": 1, "end": "completed"}
        self._pending[pr_id] = {"reads": script["reads"], "end": script["end"]}
        self.prs[pr_id]["mergeStatus"] = "queued"
        return _Reply(200, self.prs[pr_id])

    def _cancel(self, pr_id: int) -> _Reply:
        """A withdrawal (`status: active` with no `completionOptions`): 200 and `notSet`, or the scripted refusal."""
        status = self._cancels.pop(pr_id, 200)
        if status >= 400 or status == 0:
            return _Reply(status, None if status == 0 else {"message": "the completion could not be withdrawn"})
        self._pending.pop(pr_id, None)
        self.prs[pr_id]["mergeStatus"] = "notSet"
        return _Reply(200, self.prs[pr_id])

    def _patch(self, pr_id: int, text: str) -> _Reply:
        sent = self._body(text)
        if sent is None:
            return _Reply(400, {"message": "not JSON"})
        if sent.get("status") == "completed":
            return self._complete(pr_id, sent)
        if sent.get("status") == "active" and "completionOptions" not in sent:
            return self._cancel(pr_id)
        description = sent.get("description")
        if description is not None and (not isinstance(description, str) or _units(description) > DESCRIPTION_UNITS):
            return _Reply(400, {"message": "the description is too long"})
        evaluations = self._sync(pr_id)
        was_draft = bool(self.prs[pr_id].get("isDraft"))
        for key in ("description", "isDraft", "title"):
            if key in sent:
                self.prs[pr_id][key] = sent[key]
        if was_draft and sent.get("isDraft") is False:
            head = self._head_of(pr_id)
            builds = [e for e in evaluations if e["policy"]["kind"] == "build"]
            if self.publish_expires:  # Azure re-evaluates on publish: the builds are stale and nothing is started
                for evaluation in builds:
                    evaluation["expired"] = True
            elif self.publish_rebuilds:  # ... or it starts every build again
                for evaluation in builds:
                    self._start(evaluation, head)
            else:
                self._publish(evaluations, head)  # publishing starts what a draft never did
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


def relation(rel: str, number: int) -> dict[str, Any]:
    """A work item relation to item `number`, as Azure writes it (`rel` is e.g. `System.LinkTypes.Dependency-Reverse`)."""
    return {
        "rel": rel,
        "url": f"https://dev.azure.com/contoso/{PROJECT_ID}/_apis/wit/workItems/{number}",
        "attributes": {"name": "Predecessor"},
    }


_STATES = [("New", "Proposed"), ("Active", "InProgress"), ("Resolved", "Resolved"), ("Closed", "Completed")]
COMMENT_DATE = "2026-12-11T14:20:00Z"


class BoardsState:
    """The stateful Azure Boards routes of `FakeAdo.boards` (issue-160, slice A6; spec C9): work items with a `rev`,
    JSON Patch under a `test /rev` guard, a type's states, and the comments of an item. A test reads `items`,
    `comments`, `patches`, `posts` and `edits` back, and scripts a person's edit (`remove_tag`, `delete_comment`), a
    failure (`fail`) and a race (`before_patch`)."""

    def __init__(self, org: str, project: str) -> None:
        self.org, self.project = org, project
        self.items: dict[int, dict[str, Any]] = {}  # by number; each has `rev`, `fields` and `relations`
        self.states: dict[str, list[tuple[str, str]]] = {kind: list(_STATES) for kind in ("User Story", "Bug", "Epic", "Feature")}
        self.comments: dict[int, list[dict[str, Any]]] = {}  # by number, in creation order
        self.patches: list[tuple[int, list]] = []  # each item patch body, as sent, applied or refused
        self.posts: list[tuple[int, str]] = []  # (number, text) of each comment posted
        self.edits: list[tuple[int, int, str]] = []  # (number, comment id, text) of each comment edited
        self.wiql_ids: list[int] | None = None  # what a WIQL query answers: None is every item, in insertion order
        self.queries: list[str] = []  # the text of each WIQL query sent
        self.batches: list[dict[str, Any]] = []  # the body of each `workitemsbatch` sent
        self.before_patch: Callable[[int], None] | None = None  # called under no lock just before a patch is applied
        self.conflict_status = 412  # the reply to a failed `test /rev`
        self.create_branch: bool | int = True  # the Create branch answer: a bool is the evaluation, an int the status
        self.permission_checks: list[dict[str, Any]] = []  # the body of each permission evaluation sent
        self.created: list[tuple[str, list]] = []  # (work item type, ops) of each work item created, as sent
        self.create_reply: Callable[[dict], object] | None = None  # replaces the body a create answers (a test's odd reply)
        self._refused_relations: list[list[Any]] = []  # [rel, status, times left]
        self._fails: list[list[Any]] = []  # [method, lower-cased route prefix, status, times left, calls to let pass]
        self._next_comment = 1
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ for a test to script

    def add_item(
        self,
        number: int,
        *,
        kind: str = "User Story",
        state: str = "New",
        tags: str = "",
        title: str = "Login with SSO",
        fields: dict[str, Any] | None = None,
        relations: list | None = None,
    ) -> dict[str, Any]:
        """Add work item `number` at revision 1; `fields` are added over the standard ones."""
        with self._lock:
            standard = {
                "System.WorkItemType": kind,
                "System.State": state,
                "System.Tags": tags,
                "System.Title": title,
                "System.TeamProject": self.project,
            }
            item = {"rev": 1, "fields": {**standard, **(fields or {})}, "relations": list(relations or [])}
            self.items[number] = item
            return item

    def fail(self, method: str, route_prefix: str, status: int, times: int = 1, after: int = 0) -> None:
        """Answer the next `times` `method` calls whose route (the path after `/_apis/`, compared case-insensitively)
        starts with `route_prefix` with `status` (a 5xx, a 401, or 0 for a dropped connection), once `after` such
        calls have passed."""
        with self._lock:
            self._fails.append([method.upper(), route_prefix.lower(), status, times, after])

    def refuse_relation(self, rel: str, status: int = 400, times: int = 1) -> None:
        """Answer the next `times` item patches that add a `/relations/-` of type `rel` with `status` (a work item type
        that does not allow the link): nothing in the patch is applied."""
        with self._lock:
            self._refused_relations.append([rel, status, times])

    def delete_comment(self, number: int, comment_id: int) -> None:
        """A person deletes a comment: it stays in the list with `isDeleted` true."""
        with self._lock:
            for comment in self.comments.get(number, []):
                if comment["id"] == comment_id:
                    comment["isDeleted"] = True

    def remove_tag(self, number: int, tag: str) -> None:
        """A person removes `tag` from the item's tags in the web UI: the revision goes up."""
        with self._lock:
            item = self.items[number]
            kept = [part.strip() for part in item["fields"].get("System.Tags", "").split(";") if part.strip() != tag]
            item["fields"]["System.Tags"] = "; ".join(kept)
            item["rev"] += 1

    # ------------------------------------------------------------------ the routes

    def handle(self, method: str, path: str, query: str, text: str) -> _Reply | None:
        """The reply for one request, or None when no route here matches (the fake then answers 404)."""
        parts = [unquote(part) for part in path.split("/")]
        if len(parts) < 3 or parts[0] != "" or parts[1] != self.org:
            return None
        if parts[2:] == ["_apis", "connectionData"] and method == "GET":
            return _connection_data(query)
        if parts[2:] == ["_apis", "security", "permissionevaluationbatch"] and method == "POST":
            return self._permission(text)
        if len(parts) < 6 or parts[2] != self.project or parts[3] != "_apis" or parts[4] != "wit":
            return None
        route = parts[5:]
        failed = self._failure(method, "wit/" + "/".join(route))
        if failed is not None:
            return failed
        kind = route[0].lower()
        if kind == "workitemtypes" and len(route) == 1 and method == "GET":
            rows = [{"name": name} for name in self.states]
            return _Reply(200, {"count": len(rows), "value": rows})
        if kind == "workitems" and len(route) == 2 and route[1].isdecimal():
            return self._item(method, int(route[1]), text)
        if kind == "workitems" and len(route) == 2 and route[1].startswith("$") and method == "POST":
            return self._create(route[1][1:], text)
        if kind == "workitems" and len(route) >= 3 and route[1].isdecimal() and route[2] == "comments":
            return self._comments(method, int(route[1]), route[3:], parse_qs(query), text)
        if kind == "wiql" and len(route) == 1 and method == "POST":
            return self._wiql(parse_qs(query), text)
        if kind == "workitemsbatch" and len(route) == 1 and method == "POST":
            return self._batch(text)
        if kind == "workitemtypes" and len(route) == 3 and route[2] == "states" and method == "GET":
            if route[1] not in self.states:
                return _Reply(404, {"message": "no such work item type"})
            rows = [{"name": name, "category": category} for name, category in self.states[route[1]]]
            return _Reply(200, {"count": len(rows), "value": rows})
        return None

    def _permission(self, text: str) -> _Reply:
        """`POST _apis/security/permissionevaluationbatch` (organization scope): one evaluation of Create branch."""
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("evaluations"), list):
            return _Reply(400, {"message": "a batch has evaluations"})
        with self._lock:
            self.permission_checks.append(body)
            answer = self.create_branch
        if not isinstance(answer, bool):
            return _Reply(answer, {"message": "scripted status"})
        return _Reply(200, {"evaluations": [{"value": answer} for _ in body["evaluations"]]})

    def _wiql(self, query: dict[str, list[str]], text: str) -> _Reply:
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("query"), str):
            return _Reply(400, {"message": "a query has text"})
        with self._lock:
            self.queries.append(body["query"])
            ids = list(self.items) if self.wiql_ids is None else list(self.wiql_ids)
        top = query.get("$top", [""])[0]
        if top.isdecimal():
            ids = ids[: int(top)]
        return _Reply(200, {"queryType": "flat", "workItems": [{"id": number} for number in ids]})

    def _batch(self, text: str) -> _Reply:
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = None
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in ids):
            return _Reply(400, {"message": "a batch has ids"})
        if "fields" in body and "$expand" in body:
            return _Reply(400, {"message": "fields and $expand cannot be used together"})
        with self._lock:
            self.batches.append(body)
            rows: list[Any] = []
            for number in ids:
                if number not in self.items:
                    rows.append(None)  # errorPolicy Omit: an item the token cannot read is null
                    continue
                row = self._reply_for(number)
                if "fields" in body:
                    asked = body["fields"]
                    row["fields"] = {k: v for k, v in {**row["fields"], "System.Id": number}.items() if k in asked}
                    row.pop("relations", None)
                rows.append(row)
        return _Reply(200, {"count": len(rows), "value": rows})

    def _failure(self, method: str, route: str) -> _Reply | None:
        with self._lock:
            for failure in self._fails:
                if failure[0] == method and failure[3] > 0 and route.lower().startswith(failure[1]):
                    if failure[4] > 0:
                        failure[4] -= 1
                        continue
                    failure[3] -= 1
                    return _Reply(failure[2], {"message": "scripted failure"})
        return None

    def _reply_for(self, number: int) -> dict[str, Any]:
        item = self.items[number]
        fields = {**item["fields"], "System.Rev": item["rev"]}
        url = f"http://127.0.0.1/{self.org}/{self.project}/_apis/wit/workItems/{number}"
        return {"id": number, "rev": item["rev"], "fields": fields, "relations": list(item["relations"]), "url": url}

    def _create(self, kind: str, text: str) -> _Reply:
        """`POST wit/workitems/$<type>`: a new item at revision 1 under the next free number from 1000 up."""
        try:
            ops = json.loads(text)
        except ValueError:
            ops = None
        if not kind or not isinstance(ops, list) or not all(isinstance(op, dict) for op in ops):
            return _Reply(400, {"message": "a create is a type and a JSON Patch"})
        fields: dict[str, Any] = {}
        relations: list = []
        for op in ops:
            path = op.get("path")
            if op.get("op") == "add" and isinstance(path, str) and path.startswith("/fields/"):
                fields[path[len("/fields/") :]] = op.get("value")
            elif op.get("op") == "add" and path == "/relations/-":
                relations.append(op.get("value"))
            else:
                return _Reply(400, {"message": "unsupported operation"})
        with self._lock:
            self.created.append((kind, ops))
            number = 1000
            while number in self.items:
                number += 1
            fields = {**fields, "System.WorkItemType": kind, "System.State": "New", "System.TeamProject": self.project}
            self.items[number] = {"rev": 1, "fields": fields, "relations": relations}
            body = self._reply_for(number)
            replace = self.create_reply
        return _Reply(200, body if replace is None else replace(body))

    def _item(self, method: str, number: int, text: str) -> _Reply:
        if method == "GET":
            with self._lock:
                return _Reply(200, self._reply_for(number)) if number in self.items else _Reply(404, {"message": "gone"})
        if method != "PATCH":
            return _Reply(404, {"message": "no scripted reply"})
        try:
            ops = json.loads(text)
        except ValueError:
            ops = None
        if not isinstance(ops, list) or not all(isinstance(op, dict) for op in ops):
            return _Reply(400, {"message": "a JSON Patch is a list of operations"})
        with self._lock:
            self.patches.append((number, ops))
            refused = self._refusal(ops)
        if refused is not None:
            return refused
        if self.before_patch is not None:
            self.before_patch(number)  # outside the lock: the hook edits the item through the public methods
        with self._lock:
            if number not in self.items:
                return _Reply(404, {"message": "gone"})
            item = self.items[number]
            fields, relations = dict(item["fields"]), list(item["relations"])
            for op in ops:
                path, name = op.get("path"), op.get("op")
                if not isinstance(path, str) or name not in ("test", "add", "replace", "remove"):
                    return _Reply(400, {"message": "bad operation"})
                if path == "/rev":
                    if name != "test":
                        return _Reply(400, {"message": "/rev is only tested"})
                    if op.get("value") != item["rev"]:
                        return _Reply(self.conflict_status, {"message": "TF26071: this work item has been changed by someone else"})
                elif path.startswith("/fields/"):
                    field_name = path[len("/fields/") :]
                    if name == "remove":
                        fields.pop(field_name, None)
                    elif name in ("add", "replace"):
                        fields[field_name] = op.get("value")
                    else:
                        return _Reply(400, {"message": "only /rev is tested"})
                elif path == "/relations/-" and name == "add":
                    relations.append(op.get("value"))
                else:
                    return _Reply(400, {"message": "unsupported path"})
            item["fields"], item["relations"], item["rev"] = fields, relations, item["rev"] + 1
            return _Reply(200, self._reply_for(number))

    def _refusal(self, ops: list) -> _Reply | None:
        """The scripted answer of the first `refuse_relation` that a `/relations/-` op of these `ops` matches (called
        under the lock); it uses one of that refusal's `times`."""
        for op in ops:
            value = op.get("value")
            if op.get("path") != "/relations/-" or not isinstance(value, dict):
                continue
            for refusal in self._refused_relations:
                if refusal[2] > 0 and value.get("rel") == refusal[0]:
                    refusal[2] -= 1
                    return _Reply(refusal[1], {"message": "TF201035: the link type is not allowed here"})
        return None

    def _comments(self, method: str, number: int, rest: list[str], query: dict[str, list[str]], text: str) -> _Reply:
        with self._lock:
            if number not in self.items:
                return _Reply(404, {"message": "gone"})
            thread = self.comments.setdefault(number, [])
            if not rest and method == "GET":
                rows = sorted(thread, key=lambda comment: comment["id"], reverse=query.get("order") == ["desc"])
                top = query.get("$top", [""])[0]
                if top.isdecimal():
                    rows = rows[: int(top)]
                return _Reply(200, {"totalCount": len(thread), "count": len(rows), "comments": [dict(row) for row in rows]})
            try:
                body = json.loads(text) if text else None
            except ValueError:
                body = None
            if not isinstance(body, dict) or not isinstance(body.get("text"), str):
                return _Reply(400, {"message": "a comment has text"})
            if not rest and method == "POST":
                comment = {
                    "id": self._next_comment,
                    "text": body["text"],
                    "createdBy": {"displayName": DISPLAY_NAME},
                    "modifiedDate": COMMENT_DATE,
                    "isDeleted": False,
                }
                self._next_comment += 1
                thread.append(comment)
                self.posts.append((number, body["text"]))
                return _Reply(200, dict(comment))
            if len(rest) == 1 and rest[0].isdecimal() and method == "PATCH":
                for comment in thread:
                    if comment["id"] == int(rest[0]):
                        comment["text"] = body["text"]
                        self.edits.append((number, comment["id"], body["text"]))
                        return _Reply(200, dict(comment))
                return _Reply(404, {"message": "no such comment"})
            return _Reply(404, {"message": "no scripted reply"})


class FakeAdo:
    def __init__(self) -> None:
        self._replies: dict[tuple[str, str], list[_Reply]] = {}
        self._once: dict[tuple[str, str], list[_Reply]] = {}
        self._state: ReposState | None = None
        self._boards: BoardsState | None = None
        self._git: tuple[Path, str | None] | None = None
        self._requests: list[dict[str, Any]] = []
        self._require_auth: str | None = None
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

    def boards(self, org: str = "contoso", project: str = "Fabrikam") -> BoardsState:
        """Install the stateful Azure Boards routes for `<org>/<project>` (work items, their comments and states). They
        answer only what no scripted reply and no Azure Repos route matches."""
        self._boards = BoardsState(org, project)
        return self._boards

    def require_auth(self, value: str | None) -> None:
        """With a value, a REST request whose `Authorization` header is not exactly it gets a 401 with an empty body
        (recorded like any request); None turns the check off. Git requests keep `serve_git`'s own check."""
        with self._lock:
            self._require_auth = value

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
                if fake._git is not None and path.lower().startswith(GIT_PREFIX.lower()):  # any case
                    self._git(path[len(GIT_PREFIX) :], query, raw)
                    return
                with fake._lock:
                    required = fake._require_auth
                if required is not None and self.headers.get("Authorization") != required:
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                scripted = fake._take(self.command, path)
                if scripted is None and fake._state is not None:
                    scripted = fake._state.handle(self.command, path, query, text)
                if scripted is None and fake._boards is not None:
                    scripted = fake._boards.handle(self.command, path, query, text)
                if scripted is None:
                    scripted = _Reply(404, {"message": "no scripted reply"})
                if scripted.status == 0:  # a dropped connection: no reply is written at all
                    self.close_connection = True
                    return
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
