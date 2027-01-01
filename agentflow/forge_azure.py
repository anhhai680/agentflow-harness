"""The Azure Repos forge (issue-157, Azure DevOps slice A3; spec section 2 and contract C2).

An actor module, imported only inside `forge.for_repo` when Azure DevOps is on. Every Azure request goes through
`ado_http`; this module runs no process and imports neither `subprocess` nor `forge_github`. A pull request URL is
untrusted input: it is checked against the repository's own `origin` before any token read or request, and the URL
the forge hands back is built from `origin` and the integer id a reply gives, never taken from a reply.

`AzureForge` does nothing at construction. A method that calls Azure resolves `origin`, the connection and the
repository's GUID once, reads the token into a local variable for that method only, and raises `HostError` with a
fixed text (`ado_http`'s kind texts or this module's C6 lines): no text holds a token, a header or reply text.
"""

from __future__ import annotations

import dataclasses
import re
import time
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import ado_auth, ado_http, auto_merge, azure_checks, integrations, integrations_run, layers, pr_fit
from agentflow.ci_evidence import _text
from agentflow.forge import (
    AZURE_REPOS,
    Check,
    CommitChecks,
    HostError,
    ManualJob,
    MergeState,
    MergeTimeout,
    Policy,
    PrRef,
    Remote,
    Requeue,
)
from agentflow.integrations import Connection

if TYPE_CHECKING:
    from agentflow.config import Config

NOT_AZURE_ORIGIN = "origin is not an Azure Repos remote, so agentflow will not call Azure Repos for it."
OTHER_REPO_URL = "That pull request URL is not one of this repository's, so agentflow will not use it."
BODY_UNREADABLE = "The pull request description file could not be read."
RERUN_NEEDS_PR = "On Azure Repos a build is run again through its pull request's policy, not by its check."
REFUSED_TO_COMPLETE = "Azure Repos refused to complete the pull request: {word}."
MERGE_TIMEOUT = "The pull request did not complete in time."
_COMPLETION_FAILURES = ("conflicts", "rejectedByPolicy", "failure")  # a `mergeStatus` that ends a completion

_SEG = r"(?!\.\.?/)(?![^/]*(?i:%(?:2f|5c)))[A-Za-z0-9._~%-]{1,128}"
_ID = r"[1-9][0-9]{0,8}"
PR_URL = re.compile(
    rf"https://dev\.azure\.com/(?P<org>{_SEG})/(?P<project>{_SEG})/_git/(?P<repo>{_SEG})/pullrequest/(?P<id>{_ID})"
    rf"|https://(?P<vorg>[a-z0-9][a-z0-9-]{{0,49}})\.visualstudio\.com/(?:DefaultCollection/)?"
    rf"(?P<vproject>{_SEG})/_git/(?P<vrepo>{_SEG})/pullrequest/(?P<vid>{_ID})"
)
_TAIL = re.compile(rf"/pullrequest/(?P<id>{_ID})\Z")
_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_SHA = re.compile(r"[0-9a-fA-F]{40}")
_DEV_ORIGIN = "https://dev.azure.com"
# A branch name safe to push and to ask Azure about: git's ref-format rules as one pattern (1 to 250 characters, no
# `..`, `//`, leading or trailing `/` or `.`, no leading `-`, no component starting with `.` or ending `.lock`).
_BRANCH = re.compile(
    r"(?!.*\.\.)(?!.*//)(?!.*/\.)(?!.*\.lock(?:/|\Z))(?![-/.])(?!.*[/.]\Z)[A-Za-z0-9._/-]{1,250}"
)

_WORK_ITEM = re.compile(r"[1-9][0-9]{0,9}")
_MARKER = "agentflow.prBody"  # the property that marks the runner's full-description thread
_THREAD_MAX = 10**10  # a thread id is 1 to 10 digits

_STATE = {"active": "OPEN", "completed": "MERGED", "abandoned": "CLOSED"}
_MERGEABLE = {
    "succeeded": "MERGEABLE",
    "conflicts": "CONFLICTING",
    "notSet": "UNKNOWN",
    "queued": "UNKNOWN",
    "rejectedByPolicy": "UNKNOWN",
    "failure": "UNKNOWN",
}

# Process-lifetime caches, never written to disk: the repository's GUID and its project's GUID by (origin url, org,
# project, repo name), and the authenticated user's id by (connection origin, organization).
_REPO_IDS: dict[tuple[str, str, str, str], str] = {}
_PROJECT_IDS: dict[tuple[str, str, str, str], str] = {}
_USER_IDS: dict[tuple[str, str], str] = {}
_ROWS_MAX = 100  # the evaluations read from one reply: a hostile reply cannot make the forge read a build for each of thousands
_BUILDS_MAX = 50  # the builds of a pull request one `checks_at` reads (one page, no continuation)
_UNPROVEN_MAX = 20  # the names of the builds that prove nothing, which `checks_at` reports
NO_BUILD = "that check is not a build of this repository."
NO_FAILED_TASK = "the build has no failed task with a log."
_STATUS_STATES = {  # a commit status's `state`, as the commit-status words `ci_evidence.judge` reads (`notApplicable`: none)
    "succeeded": "success",
    "failed": "failure",
    "error": "error",
    "pending": "pending",
    "notSet": "pending",
}


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _definition_of(row: object) -> int | None:
    """The id of the build definition an evaluation row's policy is configured with."""
    configuration = row.get("configuration") if isinstance(row, dict) else None
    settings = configuration.get("settings") if isinstance(configuration, dict) else None
    context = row.get("context") if isinstance(row, dict) else None
    found = _int(settings.get("buildDefinitionId")) if isinstance(settings, dict) else None
    return found if found is not None else _int(context.get("buildDefinitionId")) if isinstance(context, dict) else None


def _log_unavailable(reason: str) -> str:
    return f"(Azure DevOps could not give this log: {reason})"


def _failed_tasks(timeline: object) -> list[tuple[str, int, int | None]]:
    """The first `FAILED_RECORDS_MAX` failed `Task` records of a build's timeline (the leaves: a `Job` or `Stage` is a
    parent of one) that have an integer log id, as (cleaned name, log id, line count or None), in timeline order."""
    records = timeline.get("records") if isinstance(timeline, dict) else None
    found: list[tuple[str, int, int | None]] = []
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict) or record.get("type") != "Task" or record.get("result") != "failed":
            continue
        log = record.get("log")
        log = log if isinstance(log, dict) else {}
        log_id = _int(log.get("id"))
        if log_id is None or not 0 < log_id < 10**10:
            continue
        found.append((_text(record.get("name")) or "task", log_id, _int(log.get("lineCount"))))
        if len(found) == azure_checks.FAILED_RECORDS_MAX:
            break
    return found


def _long(line_count: int | None) -> bool:
    """Whether a log's line count says it has more lines than the tail `failed_log` keeps."""
    return line_count is not None and azure_checks.LOG_LINES_MAX < line_count < 10**10


def _log_text(reply: object, token: str) -> str:
    """The last `LOG_LINES_MAX` lines of a log reply (`{count, value: [line, ...]}`), the token redacted."""
    lines = reply.get("value") if isinstance(reply, dict) else None
    if not isinstance(lines, list):
        raise ado_http.AdoError("refused")
    kept = [ado_http.redact(line, token) for line in lines if isinstance(line, str)]
    return "\n".join(kept[-azure_checks.LOG_LINES_MAX :])


def _token(conn: Connection) -> str:
    """The connection's token, a local of the caller. A token that cannot be had is a `HostError` whose text, for the
    Azure CLI, says what to do ("run `az login`"), so a stopped run tells the person."""
    try:
        return ado_auth.token(conn)
    except ado_auth.AdoAuthError as exc:
        raise HostError(ado_auth.stop_text(exc)) from None


def _quote(segment: str) -> str:
    return urllib.parse.quote(segment, safe="")


def _same(raw: str, wanted: str) -> bool:
    return urllib.parse.unquote(raw).casefold() == wanted.casefold()


def _guid(reply: object, *keys: str) -> str:
    """The GUID at `reply[keys[0]][keys[1]]...`; any other shape is `AdoError("refused")`."""
    value = reply
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    if not isinstance(value, str) or _GUID.fullmatch(value) is None:
        raise ado_http.AdoError("refused")
    return value


def _commit(pr: dict) -> str | None:
    """The source commit's sha (lower case) when the reply holds exactly a 40-hex one, else None."""
    commit = pr.get("lastMergeSourceCommit")
    sha = commit.get("commitId") if isinstance(commit, dict) else None
    return sha.lower() if isinstance(sha, str) and _SHA.fullmatch(sha) else None


def _branch_ok(name: object) -> bool:
    """True for a plain branch name (see `_BRANCH`); no process runs."""
    return isinstance(name, str) and _BRANCH.fullmatch(name) is not None


def _pr_number(reply: object) -> int:
    """The `pullRequestId` of a created or listed pull request (1 to 9 digits, an int), else `AdoError("refused")`."""
    number = reply.get("pullRequestId") if isinstance(reply, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or not 0 < number < 10**9:
        raise ado_http.AdoError("refused")
    return number


def _marked(properties: object) -> bool:
    """True when a thread's `properties` hold the body marker in Azure's form: an object whose `$value` is `"1"`."""
    mark = properties.get(_MARKER) if isinstance(properties, dict) else None
    return isinstance(mark, dict) and mark.get("$value") == "1"


def _read_body(body_file: Path) -> str:
    try:
        return Path(body_file).read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise HostError(BODY_UNREADABLE) from None


class AzureForge:
    name = AZURE_REPOS

    def __init__(self, repo: Path, cfg: Config) -> None:
        self._repo = repo
        self._cfg = cfg
        self._resolved: tuple[Remote, Connection] | None = None
        self._threads: dict[str, str] = {}  # a pull request's built URL -> the runner's body thread id

    # ------------------------------------------------------------------ resolution

    def _where(self) -> tuple[Remote, Connection]:
        """`origin`'s remote and the user's connection for it, resolved once per object. The connection is addressed
        at the origin's project, so a connection for a whole organization reaches this repository's project."""
        if self._resolved is None:
            remote = Remote.parse(integrations_run._origin_url(self._repo))
            if remote is None or remote.host != AZURE_REPOS:
                raise HostError(NOT_AZURE_ORIGIN)
            try:
                conn = integrations_run.connection_for(self._repo, self._cfg)
            except layers.LayerError as exc:
                raise HostError(str(exc)) from None
            if conn is None:
                raise HostError(integrations.NO_CONNECTION_LINE)
            self._resolved = (remote, dataclasses.replace(conn, project=remote.project or conn.project))
        return self._resolved

    def _pr_id(self, url: str) -> int:
        """The pull request id of `url`, which must be one of this repository's (else `OTHER_REPO_URL`)."""
        remote, conn = self._where()
        match = PR_URL.fullmatch(url) if isinstance(url, str) else None
        if match is None:
            raise HostError(OTHER_REPO_URL)
        dev = match["org"] is not None
        if dev != (conn.origin == _DEV_ORIGIN):
            raise HostError(OTHER_REPO_URL)
        org, project, repo, number = (
            (match["org"], match["project"], match["repo"], match["id"])
            if dev
            else (match["vorg"], match["vproject"], match["vrepo"], match["vid"])
        )
        if not (_same(org, remote.org) and _same(project, remote.project) and _same(repo, remote.repo)):
            raise HostError(OTHER_REPO_URL)
        return int(number)

    def _key(self, remote: Remote) -> tuple[str, str, str, str]:
        return (str(integrations_run._origin_url(self._repo)), remote.org, remote.project, remote.repo)

    def _read_repository(self, conn: Connection, token: str, remote: Remote) -> None:
        """The repository `GET`: its GUID is cached (a reply without one is refused and caches nothing), and so is its
        project's GUID when the reply has a valid one."""
        key = self._key(remote)
        reply = ado_http.request(conn, token, "GET", ["git", "repositories", remote.repo])
        _REPO_IDS[key] = _guid(reply, "id")
        try:
            _PROJECT_IDS[key] = _guid(reply, "project", "id")
        except ado_http.AdoError:
            _PROJECT_IDS.pop(key, None)

    def _repo_id(self, conn: Connection, token: str, remote: Remote) -> str:
        if self._key(remote) not in _REPO_IDS:
            self._read_repository(conn, token, remote)
        return _REPO_IDS[self._key(remote)]

    def _project_id(self, conn: Connection, token: str, remote: Remote) -> str:
        """The project's GUID, from the same repository `GET` as `_repo_id` (one request serves both)."""
        key = self._key(remote)
        if key not in _PROJECT_IDS:
            self._read_repository(conn, token, remote)
        if key not in _PROJECT_IDS:
            raise ado_http.AdoError("refused")
        return _PROJECT_IDS[key]

    def _user_id(self, conn: Connection, token: str) -> str:
        key = (conn.origin, conn.org)
        if key not in _USER_IDS:
            reply = ado_http.request(
                conn, token, "GET", ["connectionData"], project=False, api_version=ado_http.CONNECTION_DATA_API_VERSION
            )
            _USER_IDS[key] = _guid(reply, "authenticatedUser", "id")
        return _USER_IDS[key]

    def _url(self, remote: Remote, pr_id: int) -> str:
        """The web URL of pull request `pr_id`, built from `origin` (each segment quoted whole)."""
        conn = self._where()[1]
        tail = f"{_quote(remote.project)}/_git/{_quote(remote.repo)}/pullrequest/{pr_id}"
        if conn.origin == _DEV_ORIGIN:
            return f"{_DEV_ORIGIN}/{_quote(remote.org)}/{tail}"
        return f"{conn.origin}/{tail}"

    def _open(self, url: str) -> tuple[Connection, str, str, int]:
        """After the URL check: the connection, the token (a local of the caller), the repository GUID and the id."""
        pr_id = self._pr_id(url)
        remote, conn = self._where()
        token = _token(conn)
        return conn, token, self._repo_id(conn, token, remote), pr_id

    def _read_pr(self, conn: Connection, token: str, repo_id: str, pr_id: int) -> dict:
        reply = ado_http.request(conn, token, "GET", ["git", "repositories", repo_id, "pullrequests", str(pr_id)])
        if not isinstance(reply, dict):
            raise ado_http.AdoError("refused")
        return reply

    def _get_pr(self, url: str) -> tuple[Connection, str, str, int, dict]:
        conn, token, repo_id, pr_id = self._open(url)
        return conn, token, repo_id, pr_id, self._read_pr(conn, token, repo_id, pr_id)

    # ------------------------------------------------------------------ reads

    def pr_head(self, wt: Path, url: str) -> str:
        return _commit(self._get_pr(url)[4]) or ""

    def pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState:
        """The pull request's state. `merge_state` is `UNKNOWN` unless `policies` is true and the pull request is open
        and not a draft: then it is derived from the policy evaluations (`azure_checks.merge_state`), and `UNKNOWN`
        again when they cannot be read."""
        conn, token, _, pr_id, pr = self._get_pr(url)
        base = self._merge_state_of(pr, pr_id)
        if not policies or base.state != "OPEN" or base.draft:
            return base
        try:
            found, proven = self._policies(conn, token, self._where()[0], pr_id, base.head)
        except HostError:
            return dataclasses.replace(base, merge_state="UNKNOWN")
        return dataclasses.replace(base, merge_state=azure_checks.merge_state(found, proven, base.mergeable))

    def _merge_state_of(self, pr: dict, pr_id: int) -> MergeState:
        number = pr.get("pullRequestId")
        head, title = _commit(pr), pr.get("title")
        status, merge = pr.get("status"), pr.get("mergeStatus")
        draft, source = pr.get("isDraft", False), pr.get("sourceRefName")
        if (
            not isinstance(number, int)
            or isinstance(number, bool)
            or number != pr_id
            or head is None
            or not isinstance(title, str)
            or not isinstance(status, str)
            or status not in _STATE
            or not isinstance(draft, bool)
            or (merge is not None and (not isinstance(merge, str) or merge not in _MERGEABLE))
        ):
            raise ado_http.AdoError("refused")
        branch = (
            source.removeprefix("refs/heads/") if isinstance(source, str) and source.startswith("refs/heads/") else ""
        )
        return MergeState(
            mergeable=_MERGEABLE.get(merge, "UNKNOWN"),
            merge_state="UNKNOWN",
            head=head,
            title=title,
            number=number,
            state=_STATE[status],
            draft=draft,
            branch=branch,
        )

    def pr_mergeable(self, wt: Path, url: str) -> str:
        try:
            return self.pr_merge_state(wt, url).mergeable
        except HostError:
            return "UNKNOWN"

    # ------------------------------------------------------------------ the draft PR, its description and thread

    def create_draft_pr(
        self, wt: Path, base: str, branch: str, title: str, body_file: Path, *, work_item: str | None = None
    ) -> str:
        body = _read_body(body_file)
        remote, conn = self._where()
        token = _token(conn)
        repo_id = self._repo_id(conn, token, remote)
        source, target = f"refs/heads/{branch}", f"refs/heads/{base}"
        sent: dict[str, object] = {
            "sourceRefName": source,
            "targetRefName": target,
            "title": title,
            "description": pr_fit.fit(body)[0],
            "isDraft": True,
        }
        if isinstance(work_item, str) and _WORK_ITEM.fullmatch(work_item):
            sent["workItemRefs"] = [{"id": work_item}]
        try:
            reply = ado_http.request(conn, token, "POST", ["git", "repositories", repo_id, "pullrequests"], body=sent)
        except ado_http.AdoError as exc:
            if exc.kind != "conflict":
                raise
            return self._adopt(conn, token, repo_id, remote, source, target, body, exc)
        pr_id = _pr_number(reply)
        url = self._url(remote, pr_id)
        self._ensure_thread(conn, token, repo_id, pr_id, url, body, fresh=True)
        return url

    def _adopt(
        self,
        conn: Connection,
        token: str,
        repo_id: str,
        remote: Remote,
        source: str,
        target: str,
        body: str,
        conflict: ado_http.AdoError,
    ) -> str:
        """D9: a refused create is answered by the runner's own earlier draft, found by its two refs, and only when it is
        the one active pull request there, a draft the authenticated user opened; anything else is the conflict."""
        try:
            found = ado_http.pages(
                conn,
                token,
                ["git", "repositories", repo_id, "pullrequests"],
                query={
                    "searchCriteria.sourceRefName": source,
                    "searchCriteria.targetRefName": target,
                    "searchCriteria.status": "active",
                },
            )
            mine = self._user_id(conn, token)
        except ado_http.AdoError:
            raise conflict from None
        entry = found[0] if len(found) == 1 else None
        author = entry.get("createdBy") if isinstance(entry, dict) else None
        author_id = author.get("id") if isinstance(author, dict) else None
        if (
            not isinstance(entry, dict)
            or entry.get("isDraft") is not True
            or not isinstance(author_id, str)
            or author_id.casefold() != mine.casefold()
        ):
            raise conflict from None
        pr_id = _pr_number(entry)
        url = self._url(remote, pr_id)
        self._patch_description(conn, token, repo_id, pr_id, body)
        self._ensure_thread(conn, token, repo_id, pr_id, url, body, fresh=False)
        return url

    def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None:
        body = _read_body(body_file)
        conn, token, repo_id, pr_id = self._open(url)
        self._patch_description(conn, token, repo_id, pr_id, body)
        self._ensure_thread(conn, token, repo_id, pr_id, self._url(self._where()[0], pr_id), body, fresh=False)

    def _patch_description(self, conn: Connection, token: str, repo_id: str, pr_id: int, body: str) -> None:
        ado_http.request(
            conn,
            token,
            "PATCH",
            ["git", "repositories", repo_id, "pullrequests", str(pr_id)],
            body={"description": pr_fit.fit(body)[0]},
        )

    def _find_thread(self, conn: Connection, token: str, repo_id: str, pr_id: int) -> tuple[int, int, str] | None:
        """The runner's body thread: (thread id, first comment id, content), or None. A thread qualifies by the marker
        and by its first comment's author being the authenticated user; the lowest id of those wins."""
        mine = self._user_id(conn, token)
        threads = ado_http.pages(conn, token, ["git", "repositories", repo_id, "pullrequests", str(pr_id), "threads"])
        best: tuple[int, int, str] | None = None
        for thread in threads:
            if not isinstance(thread, dict) or not _marked(thread.get("properties")):
                continue
            thread_id, comments = thread.get("id"), thread.get("comments")
            first = comments[0] if isinstance(comments, list) and comments else None
            if not isinstance(first, dict) or not isinstance(thread_id, int) or isinstance(thread_id, bool):
                continue
            author = first.get("author")
            comment_id, author_id = first.get("id"), author.get("id") if isinstance(author, dict) else None
            if (
                not isinstance(author_id, str)
                or author_id.casefold() != mine.casefold()
                or not isinstance(comment_id, int)
                or isinstance(comment_id, bool)
                or not 0 < thread_id < _THREAD_MAX
            ):
                continue
            content = first.get("content")
            if best is None or thread_id < best[0]:
                best = (thread_id, comment_id, content if isinstance(content, str) else "")
        return best

    def _ensure_thread(
        self, conn: Connection, token: str, repo_id: str, pr_id: int, url: str, body: str, *, fresh: bool
    ) -> None:
        """Bring the runner's body thread to `body`: on a fresh PR create it with no find; else find it, change its first
        comment when the content differs, and create it when there is none (section 4)."""
        base = ["git", "repositories", repo_id, "pullrequests", str(pr_id), "threads"]
        found = None if fresh else self._find_thread(conn, token, repo_id, pr_id)
        if found is None:
            thread = {
                "status": "closed",
                "properties": {_MARKER: {"$type": "System.String", "$value": "1"}},
                "comments": [{"parentCommentId": 0, "commentType": 1, "content": body}],
            }
            reply = ado_http.request(conn, token, "POST", base, body=thread)
            thread_id = reply.get("id") if isinstance(reply, dict) else None
            if not isinstance(thread_id, int) or isinstance(thread_id, bool) or not 0 < thread_id < _THREAD_MAX:
                raise ado_http.AdoError("refused")
            self._threads[url] = str(thread_id)
            return
        thread_id, comment_id, content = found
        if content != body:
            ado_http.request(
                conn, token, "PATCH", [*base, str(thread_id), "comments", str(comment_id)], body={"content": body}
            )
        self._threads[url] = str(thread_id)

    def body_thread(self, wt: Path, url: str) -> str:
        """The runner's body thread id: from memory when this object created or found it, else one find. Never raises."""
        try:
            pr_id = self._pr_id(url)
            key = self._url(self._where()[0], pr_id)
            if key not in self._threads:
                conn, token, repo_id, pr_id = self._open(url)
                found = self._find_thread(conn, token, repo_id, pr_id)
                if found is None:
                    return ""
                self._threads[key] = str(found[0])
            return self._threads[key]
        except (HostError, ValueError, OSError):
            return ""

    # ------------------------------------------------------------------ writes

    def mark_ready(self, wt: Path, url: str, *, title: str | None = None) -> None:
        """Publish the draft; with `title`, in the same request (the run's own title, with no `[WIP] ` prefix)."""
        self._publish(url, title)

    def publish_wip(self, wt: Path, url: str, title: str) -> None:
        """The fallback of a build Azure would not queue: publish the draft under `title`, so Azure builds it itself."""
        self._publish(url, title)

    def _publish(self, url: str, title: str | None) -> None:
        conn, token, repo_id, pr_id = self._open(url)
        sent: dict[str, object] = {"isDraft": False}
        if title is not None:
            sent["title"] = title
        ado_http.request(
            conn, token, "PATCH", ["git", "repositories", repo_id, "pullrequests", str(pr_id)], body=sent
        )

    def comment(self, wt: Path, url: str, body: str) -> None:
        conn, token, repo_id, pr_id = self._open(url)
        thread = {"comments": [{"parentCommentId": 0, "content": body, "commentType": 1}]}
        ado_http.request(
            conn, token, "POST", ["git", "repositories", repo_id, "pullrequests", str(pr_id), "threads"], body=thread
        )

    # ------------------------------------------------------------------ links

    def pr_url_pattern(self) -> re.Pattern[str]:
        return PR_URL

    def pr_ref(self, url: str) -> PrRef | None:
        match = _TAIL.search(url)
        if match is None:
            return None
        return PrRef(match["id"], url if PR_URL.fullmatch(url) else "")

    # ------------------------------------------------------------------ CI: branch policies, builds and statuses (A4)

    def _build_url(self, remote: Remote, conn: Connection, number: int) -> str:
        """A build's web link, from `origin` and the integer id; a `visualstudio.com` connection gets its own form."""
        if conn.origin != _DEV_ORIGIN:
            remote = dataclasses.replace(remote, host=urllib.parse.urlsplit(conn.origin).hostname or "")
        return azure_checks.build_link(remote, number)

    def _policies(
        self,
        conn: Connection,
        token: str,
        remote: Remote,
        pr_id: int,
        head: str | None = None,
        *,
        running: bool = False,
    ) -> tuple[list[Policy], frozenset[int]]:
        """The pull request's policy evaluations in Azure's order, each build evaluation that has ended with the
        `result` of its build (one `GET` each; a build that cannot be read is `UNREAD`, never a raise), and the ids of
        the builds whose source commit is `head` (case-blind; none when `head` is None). With `running`, a build that
        has not ended is read too, for its proof only: its state stays the evaluation's."""
        read = ("approved", "rejected", "broken") + (("queued", "running") if running else ())
        project_id = self._project_id(conn, token, remote)
        artifact = f"vstfs:///CodeReview/CodeReviewId/{project_id}/{pr_id}"
        rows = ado_http.pages(conn, token, ["policy", "evaluations"], query={"artifactId": artifact})
        found: list[Policy] = []
        proven: set[int] = set()
        wanted = head.lower() if isinstance(head, str) else None
        for row in rows[:_ROWS_MAX]:
            one = azure_checks.policy(row)
            if one is None:
                continue
            number = one.build
            if (
                one.kind == "build"
                and number is not None
                and isinstance(row, dict)
                and row.get("status") in read
            ):
                result, source = self._build_read(conn, token, number)
                one = azure_checks.policy(row, result)
                if one is None:
                    continue
                if wanted is not None and source == wanted:
                    proven.add(number)
            found.append(one)
        return found, frozenset(proven)

    def _build_read(self, conn: Connection, token: str, number: int) -> tuple[str, str | None]:
        """Build `number`'s `result` word (`UNREAD` when it cannot be read as one) and the commit its `parameters`
        name (lower-cased), or None; one `GET`."""
        if not 0 < number < 10**10:
            return azure_checks.UNREAD, None
        try:
            reply = ado_http.request(conn, token, "GET", ["build", "builds", str(number)])
        except ado_http.AdoError:
            return azure_checks.UNREAD, None
        if not isinstance(reply, dict):
            return azure_checks.UNREAD, None
        result = reply.get("result")
        return (
            result if isinstance(result, str) else azure_checks.UNREAD,
            azure_checks.source_commit(reply.get("parameters")),
        )

    def policies(self, wt: Path, url: str) -> list[Policy] | None:
        conn, token, _, pr_id = self._open(url)
        found = self._policies(conn, token, self._where()[0], pr_id)[0]
        return found or None

    def checks(self, wt: Path, url: str) -> list[Check] | None:
        conn, token, repo_id, pr_id = self._open(url)
        remote = self._where()[0]
        pr = self._read_pr(conn, token, repo_id, pr_id)
        if pr.get("mergeStatus") == "conflicts" and _commit(pr) is None:
            return None  # no head commit: no build can be proven for it
        state = self._merge_state_of(pr, pr_id)
        # Azure starts no build while the merge conflicts, so then every build must already be there, for this head
        conflicting = state.mergeable == "CONFLICTING"
        head = state.head if conflicting else None
        found, proven = self._policies(conn, token, remote, pr_id, head, running=conflicting)
        if conflicting and not azure_checks.all_proven(found, proven):
            return None
        rows = ado_http.pages(conn, token, ["git", "repositories", repo_id, "pullrequests", str(pr_id), "statuses"])
        built = [
            Check(one.name, one.state, self._build_url(remote, conn, one.build) if one.build is not None else "")
            for one in found
            if one.kind == "build"
        ]
        posted = azure_checks.status_checks(rows)
        return built + posted or None

    def requeue(self, wt: Path, url: str, evaluation: str) -> Requeue:
        """Ask Azure to run a build policy's build again. An evaluation id that is not a GUID sends nothing."""
        self._pr_id(url)
        if not isinstance(evaluation, str) or _GUID.fullmatch(evaluation) is None:
            return Requeue("refused", None)
        conn = self._where()[1]
        token = _token(conn)
        try:
            ado_http.request(conn, token, "PATCH", ["policy", "evaluations", evaluation])
        except ado_http.AdoError as exc:
            verdict = azure_checks.requeue_verdict(exc.kind, exc.status)
            if verdict == "auth":
                raise HostError(str(exc)) from None
            return Requeue(verdict, exc.status)
        return Requeue("queued", None)

    # ------------------------------------------------------------------ CI evidence of a commit and failed logs (A4)

    def checks_at(self, wt: Path, sha: str, *, url: str = "") -> CommitChecks:
        """The builds and commit statuses that prove CI for `sha` on the pull request `url` names, as the row shapes
        `ci_evidence.judge` reads. A side that cannot be read is None; with no valid `url` or `sha`, both are, and
        nothing is requested. Never raises."""
        nothing = CommitChecks(None, None, ())
        if not isinstance(sha, str) or _SHA.fullmatch(sha) is None:
            return nothing
        try:
            pr_id = self._pr_id(url)
            remote, conn = self._where()
            token = _token(conn)
            repo_id = self._repo_id(conn, token, remote)
        except (HostError, ValueError, OSError):
            return nothing
        sha = sha.lower()
        try:
            runs: list[dict] | None
            runs, unproven = self._builds_at(conn, token, remote, repo_id, pr_id, sha)
        except (HostError, ValueError):
            runs, unproven = None, ()
        try:
            statuses = self._statuses_at(conn, token, repo_id, sha)
        except (HostError, ValueError):
            statuses = None
        return CommitChecks(runs, statuses, unproven)

    def _builds_at(
        self, conn: Connection, token: str, remote: Remote, repo_id: str, pr_id: int, sha: str
    ) -> tuple[list[dict], tuple[str, ...]]:
        """The pull request's builds that name `sha` as check-run rows, and the names of the builds that prove nothing.
        A build is named by the build policy of its definition (the definition's own name when none does), so both
        the evaluations and the builds must be read."""
        project_id = self._project_id(conn, token, remote)
        artifact = f"vstfs:///CodeReview/CodeReviewId/{project_id}/{pr_id}"
        evaluations = ado_http.pages(conn, token, ["policy", "evaluations"], query={"artifactId": artifact})
        named: dict[int, str] = {}
        for row in evaluations[:_ROWS_MAX]:
            one = azure_checks.policy(row)
            definition = _definition_of(row)
            if one is not None and one.kind == "build" and definition is not None:
                named.setdefault(definition, one.name)
        reply = ado_http.request(
            conn,
            token,
            "GET",
            ["build", "builds"],
            query={
                "repositoryId": repo_id,
                "repositoryType": "TfsGit",
                "branchName": f"refs/pull/{pr_id}/merge",
                "queryOrder": "queueTimeDescending",
                "$top": str(_BUILDS_MAX),
            },
        )
        builds = reply.get("value") if isinstance(reply, dict) else None
        if not isinstance(builds, list):
            raise ado_http.AdoError("refused")
        runs: list[dict] = []
        unproven: list[str] = []
        for build in builds[:_BUILDS_MAX]:
            if not isinstance(build, dict):
                continue
            number = build.get("id")
            definition = build.get("definition")
            definition = definition if isinstance(definition, dict) else {}
            ident = definition.get("id")
            name = named.get(ident) if isinstance(ident, int) and not isinstance(ident, bool) else None
            name = name or _text(definition.get("name"))
            if not name or not name.strip():
                continue
            proof = azure_checks.source_commit(build.get("parameters"))
            if proof is None:
                if name not in unproven and len(unproven) < _UNPROVEN_MAX:
                    unproven.append(name)
                continue
            if proof != sha or not isinstance(number, int) or isinstance(number, bool) or not 0 < number < 10**10:
                continue
            status, result = build.get("status"), build.get("result")
            runs.append(
                {
                    "id": number,
                    "name": name,
                    "status": _text(status) or "",
                    "conclusion": "success" if result == "succeeded" else _text(result),
                    "app": "azure-pipelines",
                    "url": self._build_url(remote, conn, number),
                }
            )
        return runs, tuple(unproven)

    def _statuses_at(self, conn: Connection, token: str, repo_id: str, sha: str) -> list[dict]:
        """The statuses posted on the commit `sha` itself (never on a merge commit), as commit-status rows."""
        rows = ado_http.pages(conn, token, ["git", "repositories", repo_id, "commits", sha, "statuses"])
        found: list[dict] = []
        for row in rows[:_ROWS_MAX]:
            check = azure_checks.status_check(row)  # None for any row that is not a usable status
            if check is None or check.bucket == "skipping" or not isinstance(row, dict):
                continue
            word = row.get("state")
            state = _STATUS_STATES.get(word) if isinstance(word, str) else None
            if state is None:
                continue
            found.append({"id": row["id"], "context": check.name, "state": state, "url": check.link})
        return found

    def job_of(self, check: Check) -> str | None:
        """The id of the build a check's link names, or None unless the link is exactly this repository's build link.
        Makes no request and never raises."""
        ident = azure_checks.build_of(check.link)
        if ident is None:
            return None
        try:
            remote, conn = self._where()
        except HostError:
            return None
        return ident if check.link == self._build_url(remote, conn, int(ident)) else None

    def failed_log(self, wt: Path, check: Check) -> str:
        """The tail of the logs of the failed tasks of the build `check` names, each under `## <task name>`. A log that
        cannot be read is one line, `(Azure DevOps could not give this log: <fixed text>)`; never raises."""
        try:
            return self._read_log(check, partial=True)
        except HostError as exc:
            return _log_unavailable(str(exc))

    def early_log(self, wt: Path, check: Check) -> str | None:
        """`failed_log`'s text, or None when any part of it cannot be read or is blank; never raises."""
        try:
            return self._read_log(check, partial=False)
        except HostError:
            return None

    def _read_log(self, check: Check, *, partial: bool) -> str:
        """The sections of `failed_log`; a `HostError` when there is none to give. With `partial`, a task's log that
        cannot be read is one line in its section; without it, that and a blank log are a `HostError` too."""
        ident = self.job_of(check)
        if ident is None:
            raise HostError(NO_BUILD)
        conn = self._where()[1]
        token = _token(conn)
        timeline = ado_http.request(conn, token, "GET", ["build", "builds", ident, "timeline"])
        records = _failed_tasks(timeline)
        if not records:
            raise HostError(NO_FAILED_TASK)
        sections = []
        for name, log_id, line_count in records:
            query = {"startLine": str(line_count - azure_checks.LOG_LINES_MAX + 1)} if _long(line_count) else None
            try:
                reply = ado_http.request(conn, token, "GET", ["build", "builds", ident, "logs", str(log_id)], query=query)
                body = _log_text(reply, token)
                if not partial and not body.strip():
                    raise HostError("a failed task's log is blank")
            except HostError as exc:
                if not partial:
                    raise
                body = _log_unavailable(str(exc))
            sections.append(f"## {ado_http.redact(name, token)}\n{body}")
        return "\n".join(sections)

    def rerun(self, wt: Path, checks: Sequence[Check], *, seen_manual: Sequence[ManualJob] = ()) -> None:
        """Always refused: a rerun on Azure Repos needs the pull request. `seen_manual` is ignored."""
        raise HostError(RERUN_NEEDS_PR)

    # ------------------------------------------------------------------ completing a pull request (A5)

    @staticmethod
    def _complete_body(sha: str, method: str, title: str, number: int, trailer: str, transition: bool = False) -> dict:
        """The one completion `PATCH` body: pinned to `sha`, no auto-complete, no policy bypass, no source branch
        deletion; the commit message only when `azure_checks.merge_message` gives one. `transition` completes the
        linked work items (issue-160)."""
        options: dict[str, object] = {
            "mergeStrategy": azure_checks.STRATEGIES[method],
            "deleteSourceBranch": False,
            "bypassPolicy": False,
            "transitionWorkItems": transition,
        }
        message = azure_checks.merge_message(title, number, trailer, method)
        if message is not None:
            options["mergeCommitMessage"] = message
        return {
            "status": "completed",
            "lastMergeSourceCommit": {"commitId": sha.lower()},
            "completionOptions": options,
        }

    def _await_completion(self, conn: Connection, token: str, repo_id: str, pr_id: int, sha: str) -> bool:
        """Poll the pull request until Azure ends the completion: True when it is `completed`, False when
        `ci.timeout_min` passes with it still queued (a read that fails counts as still queued). A pull request that
        is abandoned, whose head is not `sha`, or whose `mergeStatus` is a failure word raises."""
        poll = float(self._cfg.ci.get("poll_s", 0) or 0)
        limit = float(self._cfg.ci.get("timeout_min", 0) or 0) * 60
        start = time.monotonic()
        while True:
            time.sleep(poll)
            try:
                pr = self._read_pr(conn, token, repo_id, pr_id)
            except ado_http.AdoError:
                pr = None
            if pr is not None:
                state = self._merge_state_of(pr, pr_id)
                if state.state == "MERGED":
                    return True
                word = pr.get("mergeStatus")
                if state.state == "CLOSED":
                    raise HostError(REFUSED_TO_COMPLETE.format(word="abandoned"))
                if state.head != sha.lower():
                    raise HostError(REFUSED_TO_COMPLETE.format(word="head moved"))
                if word in _COMPLETION_FAILURES:
                    raise HostError(REFUSED_TO_COMPLETE.format(word=word))
            if time.monotonic() - start >= limit:
                return False

    def _withdraw(self, conn: Connection, token: str, repo_id: str, pr_id: int) -> bool:
        """Ask Azure to drop a completion it has not finished; True when it accepted, False when it refused."""
        try:
            ado_http.request(
                conn,
                token,
                "PATCH",
                ["git", "repositories", repo_id, "pullrequests", str(pr_id)],
                body={"status": "active"},
            )
        except ado_http.AdoError:
            return False
        return True

    def merge(
        self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str, *, transition: bool = False
    ) -> None:
        """Complete the pull request, pinned to `sha`, and return when Azure says `completed`; with `transition` Azure also
        completes the work items linked to it. Bad input is a
        `ValueError` before any request. A refusal, a failed completion or a moved head is a `HostError` with a fixed
        text; a completion still queued at `ci.timeout_min` is withdrawn and raises `MergeTimeout`."""
        if method not in auto_merge.MERGE_METHODS:
            raise ValueError("unknown merge method")
        if not isinstance(sha, str) or _SHA.fullmatch(sha) is None:
            raise ValueError("sha is not a commit")
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise ValueError("number is not a pull request number")
        if not isinstance(title, str) or not isinstance(trailer, str):
            raise ValueError("title and trailer must be text")
        if not isinstance(transition, bool):
            raise ValueError("transition must be true or false")
        conn, token, repo_id, pr_id = self._open(url)
        path = ["git", "repositories", repo_id, "pullrequests", str(pr_id)]
        try:
            ado_http.request(conn, token, "PATCH", path, body=self._complete_body(sha, method, title, number, trailer, transition))
        except ado_http.AdoError:
            raise HostError(REFUSED_TO_COMPLETE.format(word="refused")) from None
        if self._await_completion(conn, token, repo_id, pr_id, sha):
            return
        raise MergeTimeout(MERGE_TIMEOUT, self._withdraw(conn, token, repo_id, pr_id))

    # ------------------------------------------------------------------ merged pull requests (A5)

    def _completed(self, query: dict[str, str]) -> list[object]:
        """One page of the completed pull requests into `project.fork_from`, narrowed by `query`: the rows of the
        reply's `value`. A failed read or a reply with no list raises."""
        remote, conn = self._where()
        token = _token(conn)
        repo_id = self._repo_id(conn, token, remote)
        criteria = {
            "searchCriteria.status": "completed",
            "searchCriteria.targetRefName": f"refs/heads/{self._cfg.project.fork_from}",
            **query,
        }
        reply = ado_http.request(conn, token, "GET", ["git", "repositories", repo_id, "pullrequests"], query=criteria)
        rows = reply.get("value") if isinstance(reply, dict) else None
        if not isinstance(rows, list):
            raise ado_http.AdoError("refused")
        return rows

    def merged_branches(self, wt: Path, limit: int) -> set[str]:
        """The source branch names of the most recent completed pull requests into the base branch (one page, at most
        `limit` and never more than 200). A row whose source is not a plain branch name is dropped."""
        top = str(min(max(limit, 1), 200))
        found: set[str] = set()
        for row in self._completed({"$top": top})[:200]:
            source = row.get("sourceRefName") if isinstance(row, dict) else None
            if isinstance(source, str) and source.startswith("refs/heads/") and _branch_ok(source[len("refs/heads/") :]):
                found.add(source[len("refs/heads/") :])
        return found

    def branch_merged(self, wt: Path, branch: str) -> bool:
        """Whether a completed pull request from `branch` into the base branch exists. A name that is not a plain branch
        name is False, with no request."""
        if not _branch_ok(branch):
            return False
        want = f"refs/heads/{branch}"
        rows = self._completed({"searchCriteria.sourceRefName": want, "$top": "1"})
        return any(isinstance(row, dict) and row.get("sourceRefName") == want for row in rows[:1])


def forge_for(repo: Path, cfg: Config) -> AzureForge:
    """A new `AzureForge`: no process, file, token or request."""
    return AzureForge(repo, cfg)
