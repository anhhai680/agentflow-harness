"""A loopback GitLab for the tests (issue-279), in the manner of `fake_ado.py`.

It answers what `reply` scripted and, after `serve`, the calls of one project from its stores: the merge requests of
`mrs` (issue-280, C4), the pipelines that `plan` and `head_of` make (issue-281, "Contracts this module needs") and the
issues, links and labels of `issues`, `links` and `labels` (issue-283, "Contracts this module needs").
Anything else is a 404. It records each request, with whether a token came and never its value.

No test may start or retry a single job: a request for that fails the `with` block when it is left. So does a request
for a rebase, and a merge call that isn't pinned to a sha, would remove the source branch or holds another field. So does
a request that deletes an issue, changes a state (`state_event`), edits an issue beyond its labels, or sends a `title`,
`description` or `body` with a line that starts with `/`.
"""

from __future__ import annotations

import itertools
import json
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qsl, quote

_ONE_JOB = re.compile(r"/jobs/[^/]+/(?:play|retry)\Z")
_MERGE_CALL = re.compile(r"/merge_requests/[^/]+/merge\Z")
_MERGE_FIELDS = {"sha", "should_remove_source_branch", "squash", "merge_commit_message", "squash_commit_message"}
_AN_ISSUE = re.compile(r"/projects/[^/]+/issues/[^/]+")
_LABEL_FIELDS = {"add_labels", "remove_labels"}
_TEXT_FIELDS = ("title", "description", "body")
_PREPARED_AT = "2026-01-01T00:00:00Z"
_THE_MR = object()  # `on_merge`'s default body
_ACTIVE = ("running", "pending", "preparing", "waiting_for_resource", "scheduled")


def env(fake: "FakeGitLab") -> dict[str, str]:
    """The environment that makes `gitlab_http` talk to `fake`: its test seam, and the switch that allows the seam."""
    return {"AGENTFLOW_TESTING": "1", "AGENTFLOW_GITLAB_BASE": fake.url}


def job(name: str, status: str = "success", *, allow: bool = False, log: str | bytes = "",
        child: dict | None = None) -> dict:
    """One job of a `state`, or one commit status an outside tool posted (which may also hold a `target_url`). `child`
    is the child pipeline's `state`, which makes this a trigger job; `{}` is a trigger job without a child pipeline."""
    return {"name": name, "status": status, "allow_failure": allow, "log": log, "child": child}


def state(*jobs: dict, status: str = "", statuses: Sequence[dict] = (), sha: str = "",
          parents: Sequence[str] | None = (), yaml_errors: str | None = None) -> dict:
    """One moment of a pipeline. `status=""` follows from the jobs. With no job, no `status` and no `yaml_errors` there
    is no pipeline, only the `statuses`. `sha=""` is the pushed commit; another commit has `parents`, and with None
    for them GitLab doesn't have it."""
    return {"jobs": list(jobs), "status": status, "statuses": list(statuses), "sha": sha,
            "parents": None if parents is None else list(parents), "yaml_errors": yaml_errors}


def _forbidden(method: str, path: str, sent: Any) -> bool:
    """True for a request no test may make."""
    if path.endswith("/rebase") or (method == "DELETE" and _AN_ISSUE.search(path)):
        return True
    if isinstance(sent, dict):
        if "state_event" in sent:
            return True
        if method == "PUT" and _AN_ISSUE.fullmatch(path.removeprefix("/api/v4")) and set(sent) - _LABEL_FIELDS:
            return True
        texts = [sent[key] for key in _TEXT_FIELDS if isinstance(sent.get(key), str)]
        if any(line.startswith("/") for text in texts for line in text.splitlines()):
            return True
    if not _MERGE_CALL.search(path):
        return False
    return not (isinstance(sent, dict) and "sha" in sent and sent.get("should_remove_source_branch") is False
                and set(sent) <= _MERGE_FIELDS)


def _is_pipeline(moment: dict | None) -> bool:
    return moment is not None and bool(moment["jobs"] or moment["status"] or moment["yaml_errors"])


def _status_of(moment: dict) -> str:
    """A pipeline's status, much as GitLab puts it together from its jobs."""
    if moment["status"]:
        return moment["status"]
    if moment["yaml_errors"]:
        return "failed"
    words = [one["status"] for one in moment["jobs"]
             if not (one["allow_failure"] and one["status"] in ("failed", "manual"))]
    for word in (*_ACTIVE, "failed", "canceled", "manual", "created"):
        if word in words:
            return word
    return "skipped" if words and set(words) == {"skipped"} else "success"


@dataclass
class _Run:
    """The pipeline of one pushed commit: its moments, of which `at` is the present one. None is "no pipeline"."""

    id: int
    sha: str
    moments: list[dict | None]
    at: int = 0

    @property
    def moment(self) -> dict | None:
        return self.moments[self.at]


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
        self.issues: list[dict[str, Any]] = []
        self.links: dict[int, list[dict[str, Any]]] = {}  # by an issue's `iid`
        self.labels: list[dict[str, Any]] = []
        self.closes: list[dict[str, Any]] | None = None  # None: what each `Closes #N` of the MR's description names
        self.unprepared = 0  # how many more reads of one MR show `prepared_at: null`
        self._served: tuple[str, int, int] | None = None
        # a branch's head, which an MR's `sha` then follows. Without it, that is "a" * 40 and nothing is made up.
        self.head_of: Callable[[str], str] | None = None
        self.retried: list[int] = []  # the pipelines a retry was asked for
        self._plans: list[list[dict | None]] = []
        self._retries: list[list[dict | None]] = []
        self._runs: dict[str, _Run] = {}
        self._numbers = itertools.count(101)
        self._ids: dict[tuple, int] = {}
        self._one_job: list[str] = []
        self._forbidden: list[str] = []
        # the `GET projects/:id` reply
        self.settings: Any = {"merge_method": "merge", "squash_option": "default_off", "merge_trains_enabled": False}
        self._merges: list[tuple[int, object, list[str]]] = []  # the scripted merge calls
        self._states: dict[int, list[str]] = {}  # by `iid`, what the next reads show

    def on_merge(self, status: int = 200, *, body: object = _THE_MR, reads: Sequence[str] = ("merged",)) -> None:
        """Script the next merge call: its answer, and the states the MR's later reads show one by one, the last one
        staying; with `()` the MR stays as it is."""
        with self._lock:
            self._merges.append((status, body, list(reads)))

    def show(self, iid: int, *states: str) -> None:
        """The states the next reads of MR `iid` show one by one, the last one staying."""
        with self._lock:
            self._states[iid] = list(states)

    def plan(self, *states: dict | None) -> None:
        """The moments of the next pushed sha's pipeline; None is "no pipeline". A sha gets its pipeline the first
        time the merge request shows it. With `head_of` set and no plan left, that is one passing job `test`."""
        with self._lock:
            self._plans.append(list(states))

    def after_retry(self, *states: dict) -> None:
        """What the pipeline that is retried next does from then on."""
        with self._lock:
            self._retries.append(list(states))

    def tick(self) -> None:
        """Each pipeline goes to its next moment; the last one stays."""
        with self._lock:
            for run in self._runs.values():
                run.at = min(run.at + 1, len(run.moments) - 1)

    def serve(self, project: str, *, user_id: int = 7, project_id: int = 11) -> None:
        """Answer C4's requests for `project` (its full path; letter case ignored, as GitLab does) and `GET user`."""
        self._served = (project, user_id, project_id)

    def add_merged(self, source: str, target: str = "main", **change: object) -> dict[str, Any]:
        """A merged entry of `mrs` from the served project itself, with `change` laid over it."""
        with self._lock:
            iid = len(self.mrs) + 1
            project_id = 11 if self._served is None else self._served[2]
            mr = {"id": 1000 + iid, "iid": iid, "project_id": project_id, "state": "merged", "draft": False,
                  "title": source, "source_branch": source, "target_branch": target, "source_project_id": project_id,
                  "target_project_id": project_id, "sha": "a" * 40, "head_pipeline": None, "has_conflicts": False,
                  "notes": [], **change}
            self.mrs.append(mr)
        return mr

    def add_issue(self, iid: int, **change: object) -> dict[str, Any]:
        """An entry of `issues` in the served project, open, of type `issue` and not confidential, with `change` laid
        over it."""
        with self._lock:
            return self._new_issue(iid, change)

    def _new_issue(self, iid: int, change: Mapping[str, object]) -> dict[str, Any]:
        project_id = 11 if self._served is None else self._served[2]
        issue = {"id": 2000 + iid, "iid": iid, "project_id": project_id, "title": f"Issue {iid}", "description": "",
                 "state": "opened", "issue_type": "issue", "confidential": False, "labels": [], "notes": [],
                 "web_url": f"https://elsewhere.invalid/other/-/issues/{iid}", **change}
        self.issues.append(issue)
        return issue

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
        root = f"/api/v4/projects/{quote(project, safe='')}/"
        if method == "GET" and path.lower() == root[:-1].lower():
            return _Reply(200, self.settings, {})
        if path[: len(root)].lower() != root.lower():
            return None
        area, *rest = path[len(root):].split("/")
        if area == "issues":
            return self._issues(method, rest, query, sent)
        if area == "labels" and not rest and method == "POST":
            return self._create_label(sent)
        if area != "merge_requests":
            return self._ci(method, area, rest, query)
        if not rest:
            if method == "GET":
                return self._list(query)
            return self._create(sent, user_id, project_id) if method == "POST" else None
        mr = next((mr for mr in self.mrs if str(mr["iid"]) == rest[0]), None)
        if mr is None:
            return None
        if rest[1:] == ["notes"] and method == "POST":
            mr["notes"].append(sent["body"])
            return _Reply(201, {"id": len(mr["notes"]), "body": sent["body"]}, {})
        if rest[1:] == ["merge"] and method == "PUT":
            return self._merge(mr, sent)
        if rest[1:] == ["closes_issues"] and method == "GET":
            return self._page(self._closes(mr, project_id), query)
        if rest[1:] or method not in ("GET", "PUT"):
            return None
        states = self._states.get(mr["iid"])
        if method == "GET" and states:
            mr["state"] = states.pop(0) if len(states) > 1 else states[0]
        if method == "PUT":
            mr.update(sent)
            if "title" in sent:
                mr["draft"] = sent["title"].startswith("Draft:")
        view = self._view(mr)
        if method == "GET" and self.unprepared:
            self.unprepared -= 1
            view["prepared_at"] = None
        return _Reply(200, view, {})

    # ------------------------------------------------------------------ issues

    def _closes(self, mr: dict[str, Any], project_id: int) -> list[dict[str, Any]]:
        if self.closes is not None:
            return self.closes
        named = {int(number) for number in re.findall(r"\bCloses #([0-9]+)", mr.get("description") or "")}
        return [self._issue_view(issue) for issue in self.issues
                if issue["iid"] in named and issue["project_id"] == project_id]

    @staticmethod
    def _issue_view(issue: dict[str, Any]) -> dict[str, Any]:
        view = {key: value for key, value in issue.items() if key != "notes"}
        view["labels"] = list(issue["labels"])
        return view

    def _issues(self, method: str, rest: list[str], query: dict[str, str], sent: Any) -> _Reply | None:
        """The issue requests (called under the lock); an unknown `iid` is None, so a 404."""
        if not rest:
            if method == "GET":
                return self._issue_list(query)
            return self._create_issue(sent) if method == "POST" else None
        issue = next((one for one in self.issues if str(one["iid"]) == rest[0]), None)
        if issue is None:
            return None
        what = rest[1:]
        if what == ["notes"] and method == "POST":
            issue["notes"].append(sent["body"])
            return _Reply(201, {"id": len(issue["notes"]), "body": sent["body"]}, {})
        if what == ["links"]:
            if method == "GET":
                return self._page(self.links.get(issue["iid"], []), query)
            return self._create_link(issue, sent) if method == "POST" else None
        if what or method not in ("GET", "PUT"):
            return None
        if method == "PUT":
            self._relabel(issue, sent)
        return _Reply(200, self._issue_view(issue), {})

    def _issue_list(self, query: dict[str, str]) -> _Reply:
        wanted = set(query["labels"].split(",")) if "labels" in query else set()
        found = [
            self._issue_view(one) for one in self.issues
            if all(one[key] == query[key] for key in ("state", "issue_type") if key in query)
            and ("confidential" not in query or one["confidential"] is (query["confidential"] == "true"))
            and wanted <= set(one["labels"])
        ]
        if query.get("sort") == "desc":
            found.sort(key=lambda one: one["iid"], reverse=True)
        return self._page(found, query)

    def _create_issue(self, sent: dict[str, Any]) -> _Reply:
        iid = max((one["iid"] for one in self.issues), default=0) + 1
        issue = self._new_issue(iid, {"title": sent["title"], "description": sent.get("description")})
        self._relabel(issue, {"add_labels": sent.get("labels", "")})
        return _Reply(201, self._issue_view(issue), {})

    def _relabel(self, issue: dict[str, Any], sent: dict[str, Any]) -> None:
        """`add_labels` creates a label the project doesn't have, as GitLab does."""
        gone = sent.get("remove_labels", "").split(",")
        issue["labels"] = [name for name in issue["labels"] if name not in gone]
        for name in filter(None, sent.get("add_labels", "").split(",")):
            if name not in issue["labels"]:
                issue["labels"].append(name)
            if not any(label["name"] == name for label in self.labels):
                self.labels.append({"name": name})

    def _create_label(self, sent: dict[str, Any]) -> _Reply:
        if any(label["name"] == sent["name"] for label in self.labels):
            return _Reply(409, {"message": "Label already exists"}, {})
        self.labels.append(dict(sent))
        return _Reply(201, self.labels[-1], {})

    def _create_link(self, issue: dict[str, Any], sent: dict[str, Any]) -> _Reply | None:
        target = next((one for one in self.issues if one["iid"] == sent["target_issue_iid"]), None)
        if target is None:
            return None
        self.links.setdefault(issue["iid"], []).append({**self._issue_view(target), "link_type": sent["link_type"]})
        return _Reply(201, {}, {})

    def _merge(self, mr: dict[str, Any], sent: dict[str, Any]) -> _Reply:
        view = self._view(mr)
        if self._merges:
            status, body, states = self._merges.pop(0)
            self._states[mr["iid"]] = states
            return _Reply(status, view if body is _THE_MR else body, {})
        if sent.get("sha") != view["sha"]:
            return _Reply(409, {"message": "SHA does not match HEAD of source branch"}, {})
        if mr["state"] != "opened" or mr["draft"]:
            return _Reply(405, {"message": "405 Method Not Allowed"}, {})
        mr["state"] = "merged"
        if sent.get("squash") is True:  # `squash: false` is ignored, as GitLab does
            mr["squash"] = True
        return _Reply(200, self._view(mr), {})

    def _list(self, query: dict[str, str]) -> _Reply:
        found = [mr for mr in self.mrs if all(mr[key] == query[key] for key in
                                              ("state", "source_branch", "target_branch") if key in query)]
        if query.get("order_by") == "updated_at":  # newest first; an entry without one keeps its place at the end
            found.sort(key=lambda mr: mr.get("updated_at", ""), reverse=True)
        return self._page([self._view(mr) for mr in found], query)

    def _create(self, sent: dict[str, Any], user_id: int, project_id: int) -> _Reply:
        pair = (sent["source_branch"], sent["target_branch"])
        if any(mr["state"] == "opened" and (mr["source_branch"], mr["target_branch"]) == pair for mr in self.mrs):
            return _Reply(409, {"message": ["Another open merge request already exists for this source branch"]}, {})
        iid = len(self.mrs) + 1
        self.mrs.append({**sent, "id": 1000 + iid, "iid": iid, "project_id": project_id, "state": "opened",
                         "draft": sent["title"].startswith("Draft:"), "source_project_id": project_id,
                         "target_project_id": project_id, "author": {"id": user_id}, "sha": "a" * 40,
                         "head_pipeline": None, "has_conflicts": False, "notes": [],
                         "squash": self._squash_option() in ("always", "default_on"),
                         "web_url": f"https://elsewhere.invalid/other/-/merge_requests/{iid}"})
        return _Reply(201, self._view(self.mrs[-1]), {})

    def _squash_option(self) -> object:
        return self.settings.get("squash_option") if isinstance(self.settings, dict) else None

    def _view(self, mr: dict[str, Any]) -> dict[str, Any]:
        """A store entry as a reply: an entry that sets `detailed_merge_status` itself keeps it. A sha that has a
        pipeline shows the present moment of it. A merged one keeps the sha it had: its branch may be gone."""
        if self.head_of is not None and mr["state"] != "merged":
            mr["sha"] = self.head_of(mr["source_branch"])
        option = self._squash_option()
        squash = option == "always" or (option != "never" and mr.get("squash", False))
        view = {"detailed_merge_status": "draft_status" if mr["draft"] else "mergeable", "squash_on_merge": squash,
                "prepared_at": _PREPARED_AT, **mr}
        run = self._run(view["sha"])
        if run is not None:
            view["head_pipeline"] = self._shown(run.id, run, run.moment) if _is_pipeline(run.moment) else None
        return view

    # ------------------------------------------------------------------ pipelines

    def _id(self, *key: object) -> int:
        if key not in self._ids:
            self._ids[key] = next(self._numbers)
        return self._ids[key]

    def _run(self, sha: str) -> _Run | None:
        """The pipeline of one pushed sha, made the first time it is asked for."""
        if sha not in self._runs:
            if self._plans:
                self._runs[sha] = _Run(self._id("pipeline", sha), sha, self._plans.pop(0))
            elif self.head_of is not None:
                self._runs[sha] = _Run(self._id("pipeline", sha), sha, [state(job("test"))])
        return self._runs.get(sha)

    def _numbered(self, pipeline: int, jobs: Sequence[dict]) -> list[tuple[tuple, int, int | None, dict]]:
        """(key, job id, child pipeline id, job) of each job. The key is its name, so the id outlives the moment."""
        seen: Counter[str] = Counter()
        found = []
        for one in jobs:
            seen[one["name"]] += 1
            key = (pipeline, one["name"], seen[one["name"]])
            ident = self._id(*key)
            found.append((key, ident, self._id("child", *key) if one["child"] else None, one))
        return found

    def _pipelines(self) -> dict[int, tuple[_Run, dict]]:
        """Each pipeline there is at present, by id, with its moment: the children among them."""
        found: dict[int, tuple[_Run, dict]] = {}
        for run in self._runs.values():
            if not _is_pipeline(run.moment):
                continue
            found[run.id] = (run, run.moment)
            for _, _, child, one in self._numbered(run.id, run.moment["jobs"]):
                if child is not None:
                    found[child] = (run, one["child"])
        return found

    @staticmethod
    def _shown(ident: int, run: _Run, moment: dict) -> dict[str, Any]:
        return {"id": ident, "sha": moment["sha"] or run.sha, "status": _status_of(moment)}

    def _ci(self, method: str, area: str, rest: list[str], query: dict[str, str]) -> _Reply | None:
        """The pipeline, job and commit requests (called under the lock)."""
        if area == "repository" and rest[:1] == ["commits"] and method == "GET":
            return self._commit(rest[1:], query)
        if area == "jobs" and rest and method == "GET":
            return self._job(rest)
        if area != "pipelines" or not rest:
            return None
        pipelines = self._pipelines()
        ident = next((one for one in pipelines if str(one) == rest[0]), None)
        if ident is None:
            return None
        run, moment = pipelines[ident]
        what = rest[1:]
        if method == "POST" and what == ["retry"]:
            return self._retry(ident, run, moment)
        if method != "GET":
            return None
        if not what:
            return _Reply(200, {**self._shown(ident, run, moment), "yaml_errors": moment["yaml_errors"]}, {})
        if what not in (["jobs"], ["trigger_jobs"], ["bridges"]):
            return None
        rows = []
        for _, number, child, one in self._numbered(ident, moment["jobs"]):
            row = {"id": number, "name": one["name"], "status": one["status"], "allow_failure": one["allow_failure"]}
            trigger = one["child"] is not None
            if trigger:
                row["downstream_pipeline"] = None if child is None else self._shown(child, run, one["child"])
            if trigger == (what != ["jobs"]):
                rows.append(row)
        return self._page(rows, query)

    def _commit(self, rest: list[str], query: dict[str, str]) -> _Reply | None:
        if len(rest) == 1:
            moments = (run.moment for run in self._runs.values())
            found = next((one for one in moments if one is not None and one["sha"] == rest[0]), None)
            if found is None or found["parents"] is None:
                return None
            return _Reply(200, {"id": rest[0], "parent_ids": found["parents"]}, {})
        if rest[1:] != ["statuses"]:
            return None
        run = self._runs.get(rest[0])
        if run is None or run.moment is None:
            return self._page([], query)
        # as GitLab does, this lists the pipeline's own jobs too, under their job ids
        rows = [{"id": number, "name": one["name"], "status": one["status"], "allow_failure": one["allow_failure"],
                 "target_url": None} for _, number, _, one in self._numbered(run.id, run.moment["jobs"])]
        seen: Counter[str] = Counter()
        for one in run.moment["statuses"]:
            seen[one["name"]] += 1
            rows.append({"id": self._id("status", run.sha, one["name"], seen[one["name"]]), "name": one["name"],
                         "status": one["status"], "allow_failure": one.get("allow_failure", False),
                         "target_url": one.get("target_url")})
        return self._page(rows, query)

    def _job(self, rest: list[str]) -> _Reply | None:
        for pipeline, (_, moment) in self._pipelines().items():
            for _, number, _, one in self._numbered(pipeline, moment["jobs"]):
                if str(number) != rest[0]:
                    continue
                if rest[1:] == ["trace"]:
                    log = one["log"]
                    return _Reply(200, log.encode("utf-8") if isinstance(log, str) else log, {})
                if not rest[1:]:
                    return _Reply(200, {"id": number, "name": one["name"], "status": one["status"],
                                        "pipeline": {"id": pipeline}}, {})
        return None

    def _retry(self, ident: int, run: _Run, moment: dict) -> _Reply:
        self.retried.append(ident)
        for key, _, _, one in self._numbered(ident, moment["jobs"]):
            if one["status"] in ("failed", "canceled"):
                del self._ids[key]  # a retried job is a new one
        if self._retries:
            run.moments, run.at = self._retries.pop(0), 0
        return _Reply(201, {"id": ident}, {})

    @staticmethod
    def _page(rows: list[dict], query: dict[str, str]) -> _Reply:
        page, size = int(query.get("page", 1)), int(query.get("per_page", 20))
        more = str(page + 1) if page * size < len(rows) else ""
        return _Reply(200, rows[(page - 1) * size : page * size], {"x-next-page": more})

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
                    if _ONE_JOB.search(path):
                        fake._one_job.append(f"{self.command} {path}")
                    if _forbidden(self.command, path, payload):
                        fake._forbidden.append(f"{self.command} {path}")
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
        if self._one_job:
            raise AssertionError(f"a request to start or retry a single job: {', '.join(self._one_job)}")
        if self._forbidden:
            raise AssertionError(f"a request that may not be sent: {', '.join(self._forbidden)}")
