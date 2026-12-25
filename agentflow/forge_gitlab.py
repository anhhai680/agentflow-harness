"""The GitLab forge, for gitlab.com and self-managed GitLab (issue-280, C4 and Design §1 and §3).

An actor module, imported only inside `forge.for_repo` when the pair's switch is on. Every request goes through
`gitlab_http`, and all text that is written through `gitlab_text`, at the last moment. This module runs no process. A
merge request URL is untrusted input: it is checked against the repository's own `origin` before any token read or
request, and the URL handed back is built from `origin` and the integer `iid` of a reply, never taken from a reply.

`GitLabForge` does nothing at construction. `origin` and the connection are resolved once, on first use, and the token is
a local of each call. Pipelines are read and retried, and their logs read, through `gitlab_pipelines`. Which branches
are merged is read from the project's own merged merge requests. A merge is pinned to the pushed commit, is asked for
once, and counts only when GitLab says `merged` (issue-282, C3 and Design 1, 3 and 4). Every text of its errors is
fixed: none of a reply's words are shown.
"""

from __future__ import annotations

import contextlib
import re
import time
import urllib.parse
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from agentflow import (
    auto_merge,
    gitlab_auth,
    gitlab_checks,
    gitlab_http,
    gitlab_merge,
    gitlab_pipelines,
    gitlab_text,
    integrations,
    integrations_run,
    layers,
)
from agentflow.forge import (
    GITLAB,
    Check,
    CommitChecks,
    HostError,
    ManualJob,
    MergeSkipped,
    MergeState,
    MergeTimeout,
    Policy,
    PrRef,
    Remote,
    Requeue,
)

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.integrations_gitlab import GitLabConnection

NOT_GITLAB_ORIGIN = "origin is not a GitLab remote of this repository's host, so agentflow will not call GitLab for it."
OTHER_PROJECT_URL = "That merge request URL is not one of this repository's, so agentflow will not use it."
NOT_ON_GITLAB = "That call is for Azure Repos only, so agentflow does not make it on GitLab."
MR_NOT_OPEN = "That merge request is not open, so agentflow will not mark it ready."
BODY_UNREADABLE = "The merge request description file could not be read."
HEAD_MOVED = "The merge request's head is no longer the commit agentflow pushed."
MAY_NOT_MERGE = ("GitLab doesn't let this token merge into `{branch}`. Give its role permission to merge there in the "
                 "project's protected branch settings.")
NOT_NOW = "GitLab says this merge request can't be merged now."
MERGE_TIMEOUT = "GitLab did not finish the merge in time."

_IID = r"[1-9][0-9]{0,18}"
_ID_MAX = 10**19
_TAIL = re.compile(rf"/-/merge_requests/(?P<id>{_IID})\Z")
_NOTHING = re.compile(r"(?!)")  # the URL pattern of a repository whose `origin` is not on this GitLab
_SHA = re.compile(r"[0-9a-fA-F]{40}")
_STATE = {"opened": "OPEN", "locked": "OPEN", "closed": "CLOSED", "merged": "MERGED"}


def _refused() -> gitlab_http.GitLabError:
    return gitlab_http.GitLabError("refused")


def _positive(value: object) -> int | None:
    """`value` when it is a positive integer and no boolean, else None."""
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < _ID_MAX:
        return None
    return value


def _sha(value: object) -> str:
    """A 40-hex sha, lower-cased; anything else is `GitLabError("refused")`."""
    if not isinstance(value, str) or _SHA.fullmatch(value) is None:
        raise _refused()
    return value.lower()


def _read_body(body_file: Path) -> str:
    try:
        return Path(body_file).read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise HostError(BODY_UNREADABLE) from None


class GitLabForge:
    def __init__(self, repo: Path, cfg: Config) -> None:
        self.name: str = cfg.hosts.forge  # `gitlab` or `gitlab_enterprise`
        self._repo = repo
        self._cfg = cfg
        self._resolved: tuple[Remote, GitLabConnection] | None = None

    # ------------------------------------------------------------------ resolution

    def _remote(self) -> Remote:
        """`origin`'s remote on this pair's kind of host, else `NOT_GITLAB_ORIGIN`. It reads no token, and the user file
        only to know the self-managed hosts, so a `gitlab.com` origin needs no user file. Once `_where` has resolved it,
        it is that one."""
        if self._resolved is not None:
            return self._resolved[0]
        url = integrations_run._origin_url(self._repo)
        remote = Remote.parse(url)
        if remote is None or remote.host != GITLAB:
            try:
                remote = Remote.parse(url, integrations_run.enterprise_hosts(), integrations_run.gitlab_hosts())
            except layers.LayerError as exc:
                raise HostError(str(exc)) from None
        if remote is None or remote.host != self.name:
            raise HostError(NOT_GITLAB_ORIGIN)
        return remote

    def _where(self) -> tuple[Remote, GitLabConnection]:
        """`origin`'s remote and the user's connection for it, resolved once per object."""
        if self._resolved is None:
            remote = self._remote()
            try:
                conn = integrations_run.gitlab_connection_for(self._repo, self._cfg)
            except layers.LayerError as exc:
                raise HostError(str(exc)) from None
            if conn is None:
                raise HostError(integrations.NO_GITLAB_CONNECTION_LINE[self.name])
            self._resolved = (remote, conn)
        return self._resolved

    @contextlib.contextmanager
    def _session(self) -> Iterator[tuple[GitLabConnection, str]]:
        """The connection and its token, for one method. A refused token leaves the cache, so the next call reads it."""
        conn = self._where()[1]
        token = gitlab_auth.token(conn)
        try:
            yield conn, token
        except gitlab_http.GitLabError as exc:
            if exc.kind == "auth":
                gitlab_auth.drop_cached(conn)
            raise

    def _project(self) -> str:
        """`origin`'s whole project path, which the client quotes as one segment."""
        remote = self._where()[0]
        return f"{remote.owner}/{remote.name}"

    def _mrs(self, *more: str) -> list[str]:
        return ["projects", self._project(), "merge_requests", *more]

    @staticmethod
    def _web_path(remote: Remote) -> str:
        parts = [*remote.owner.split("/"), remote.name]
        return f"https://{remote.hostname}/{'/'.join(urllib.parse.quote(part, safe='') for part in parts)}"

    def _url(self, iid: int) -> str:
        return f"{self._web_path(self._where()[0])}/-/merge_requests/{iid}"

    def _iid(self, url: str) -> int:
        """The `iid` of `url`, which must be one of this repository's merge requests (else `OTHER_PROJECT_URL`)."""
        self._where()
        match = self.pr_url_pattern().fullmatch(url) if isinstance(url, str) else None
        if match is None:
            raise HostError(OTHER_PROJECT_URL)
        return int(match["iid"])

    # ------------------------------------------------------------------ reads

    def _read(self, conn: GitLabConnection, token: str, iid: int) -> dict:
        reply = gitlab_http.get(conn, token, self._mrs(str(iid)))
        if not isinstance(reply, dict) or _positive(reply.get("iid")) != iid:
            raise _refused()
        return reply

    def _get(self, url: str) -> tuple[int, dict]:
        iid = self._iid(url)
        with self._session() as (conn, token):
            return iid, self._read(conn, token, iid)

    def pr_head(self, wt: Path, url: str) -> str:
        sha = self._get(url)[1].get("sha")
        return "" if sha is None else _sha(sha)

    def pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState:
        iid, mr = self._get(url)
        title, state, draft, source = (mr.get(key) for key in ("title", "state", "draft", "source_branch"))
        if (
            not isinstance(title, str)
            or not isinstance(state, str)
            or state not in _STATE
            or not isinstance(draft, bool)
            or not isinstance(source, str)
        ):
            raise _refused()
        mergeable, merge_state = gitlab_checks.merge_state(mr)
        return MergeState(
            mergeable=mergeable,
            merge_state=merge_state,
            head=_sha(mr.get("sha")),
            title=gitlab_text.strip_draft(title),
            number=iid,
            state=_STATE[state],
            draft=draft,
            branch=source,
        )

    def pr_mergeable(self, wt: Path, url: str) -> str:
        try:
            return self.pr_merge_state(wt, url).mergeable
        except HostError:
            return "UNKNOWN"

    # ------------------------------------------------------------------ the draft and its description

    def create_draft_pr(
        self, wt: Path, base: str, branch: str, title: str, body_file: Path, *, work_item: str | None = None
    ) -> str:
        """Open the draft, or take over the runner's own earlier one. `work_item` is ignored, as on GitHub."""
        body = _read_body(body_file)
        with self._session() as (conn, token):
            sent = {
                "source_branch": branch,
                "target_branch": base,
                "title": gitlab_text.title(title, draft=True),
                "description": gitlab_text.safe(body),
                "remove_source_branch": False,
            }
            try:
                reply = gitlab_http.send(conn, token, "POST", self._mrs(), sent)
            except gitlab_http.GitLabError as exc:
                if exc.kind != "conflict":
                    raise
                return self._adopt(conn, token, base, branch, body, exc)
            iid = _positive(reply.get("iid")) if isinstance(reply, dict) else None
            if iid is None or reply.get("draft") is not True:
                raise _refused()
            return self._url(iid)

    def _adopt(
        self,
        conn: GitLabConnection,
        token: str,
        base: str,
        branch: str,
        body: str,
        conflict: gitlab_http.GitLabError,
    ) -> str:
        """A refused create is answered by the runner's own earlier draft: the only open merge request of the two
        branches, from the project itself, still a draft and opened by the token's user. It gets the current
        description. Anything else is the conflict."""
        try:
            query = {"state": "opened", "source_branch": branch, "target_branch": base}
            found = gitlab_http.pages(conn, token, self._mrs(), query=query)
            user = gitlab_http.get(conn, token, ["user"])
        except gitlab_http.GitLabError as exc:
            if exc.kind == "auth":
                gitlab_auth.drop_cached(conn)
            raise conflict from None
        mine = _positive(user.get("id")) if isinstance(user, dict) else None
        entry = found[0] if len(found) == 1 else None
        if mine is None or not isinstance(entry, dict) or entry.get("draft") is not True:
            raise conflict
        author = entry.get("author")
        source = _positive(entry.get("source_project_id"))
        iid = _positive(entry.get("iid"))
        if (
            iid is None
            or source is None
            or source != _positive(entry.get("target_project_id"))
            or not isinstance(author, dict)
            or _positive(author.get("id")) != mine
        ):
            raise conflict
        self._put_description(conn, token, iid, body)
        return self._url(iid)

    def _put_description(self, conn: GitLabConnection, token: str, iid: int, body: str) -> None:
        gitlab_http.send(conn, token, "PUT", self._mrs(str(iid)), {"description": gitlab_text.safe(body)})

    def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None:
        iid = self._iid(url)  # refuses another repository's URL before any token is read
        body = _read_body(body_file)
        with self._session() as (conn, token):
            self._put_description(conn, token, iid, body)

    def body_thread(self, wt: Path, url: str) -> str:
        """`""`: a description is never cut, so there is no second copy of it."""
        return ""

    # ------------------------------------------------------------------ writes

    def comment(self, wt: Path, url: str, body: str) -> None:
        """One note. It is never retried: a repeat would be a second note."""
        iid = self._iid(url)
        with self._session() as (conn, token):
            path = self._mrs(str(iid), "notes")
            gitlab_http.send(conn, token, "POST", path, {"body": gitlab_text.safe(body)})

    def mark_ready(self, wt: Path, url: str, *, title: str | None = None) -> None:
        """Drop the draft prefix of an open merge request, keeping the title it has now."""
        if title is not None:
            raise HostError(NOT_ON_GITLAB)
        iid = self._iid(url)
        with self._session() as (conn, token):
            mr = self._read(conn, token, iid)
            state, draft, current = mr.get("state"), mr.get("draft"), mr.get("title")
            if not isinstance(state, str):
                raise _refused()
            if state != "opened":
                raise HostError(MR_NOT_OPEN)
            if draft is False:
                return
            if draft is not True or not isinstance(current, str):
                raise _refused()
            sent = {"title": gitlab_text.title(current, draft=False)}
            reply = gitlab_http.send(conn, token, "PUT", self._mrs(str(iid)), sent)
            if not isinstance(reply, dict) or reply.get("draft") is not False:
                raise _refused()

    # ------------------------------------------------------------------ links

    def pr_url_pattern(self) -> re.Pattern[str]:
        """This repository's own merge request URLs, letter case ignored; it matches nothing when `origin` is not on this
        GitLab. Never raises and reads no token."""
        try:
            remote = self._remote()
        except HostError:
            return _NOTHING
        prefix = re.escape(f"{self._web_path(remote)}/-/merge_requests/")
        return re.compile(f"{prefix}(?P<iid>{_IID})", re.IGNORECASE | re.ASCII)  # ASCII: no look-alike letters

    def pr_ref(self, url: str) -> PrRef | None:
        match = _TAIL.search(url) if isinstance(url, str) else None
        if match is None:
            return None
        return PrRef(match["id"], url if self.pr_url_pattern().fullmatch(url) else "")

    # ------------------------------------------------------------------ Azure Repos only

    def policies(self, wt: Path, url: str) -> list[Policy] | None:
        return None

    def requeue(self, wt: Path, url: str, evaluation: str) -> Requeue:
        raise HostError(NOT_ON_GITLAB)

    def publish_wip(self, wt: Path, url: str, title: str) -> None:
        raise HostError(NOT_ON_GITLAB)

    # ------------------------------------------------------------------ pipelines

    def _calls(self, wt: Path) -> tuple[gitlab_pipelines.Calls, str]:
        """The requests of `gitlab_pipelines`, bound to the project of `origin`, and that project's web URL. Each
        request is a session of its own."""
        remote = self._where()[0]
        root = ["projects", self._project()]

        def get(path: Sequence[str]) -> object:
            with self._session() as (conn, token):
                return gitlab_http.get(conn, token, [*root, *path])

        def pages(path: Sequence[str]) -> list[object]:
            with self._session() as (conn, token):
                return gitlab_http.pages(conn, token, [*root, *path])

        def trace(job: int) -> tuple[str, bool]:
            with self._session() as (conn, token):
                return gitlab_http.trace(conn, token, [*root, "jobs", str(job), "trace"])

        def retry(pipeline: int) -> None:
            with self._session() as (conn, token):
                gitlab_http.send(conn, token, "POST", [*root, "pipelines", str(pipeline), "retry"], {})

        return gitlab_pipelines.Calls(get, pages, trace, retry), self._web_path(remote)

    def checks(self, wt: Path, url: str) -> list[Check] | None:
        iid = self._iid(url)  # refuses another repository's URL before any token is read
        calls, project_url = self._calls(wt)
        return gitlab_pipelines.checks(calls, project_url, iid)

    def checks_at(self, wt: Path, sha: str, *, url: str = "") -> CommitChecks:
        """(None, None) for whatever can't be read: this method never raises."""
        if not isinstance(sha, str) or _SHA.fullmatch(sha) is None:
            return CommitChecks(None, None)
        try:
            iid = self._iid(url)
            calls, project_url = self._calls(wt)
            return gitlab_pipelines.checks_at(calls, project_url, iid, sha.lower())
        except HostError:
            return CommitChecks(None, None)

    # ------------------------------------------------------------------ logs and retries

    def job_of(self, check: Check) -> str | None:
        """The handle of the check's link when it is one this repository's checks have, else None. No token or
        request."""
        try:
            remote = self._remote()
        except HostError:
            return None
        return gitlab_pipelines.handle(self._web_path(remote), check.link)

    def failed_log(self, wt: Path, check: Check) -> str:
        """Never raises: what can't be read is one line."""
        try:
            calls, project_url = self._calls(wt)
        except HostError as exc:
            return gitlab_pipelines.no_log(exc)
        lines = int(self._cfg.context.gate_output_lines)
        return gitlab_pipelines.failed_log(calls, project_url, self.job_of(check) or "", check.link, lines)

    def rerun(self, wt: Path, checks: Sequence[Check], *, seen_manual: Sequence[ManualJob] = ()) -> None:
        calls, project_url = self._calls(wt)
        gitlab_pipelines.rerun(calls, project_url, checks, seen_manual)

    # ------------------------------------------------------------------ which branches are merged

    def _merged_page(self, conn: GitLabConnection, token: str, page: int, source: str | None = None) -> list[object]:
        """One page of the merged merge requests into `project.fork_from`, the last updated first."""
        query = {
            "state": "merged",
            **({} if source is None else {"source_branch": source}),
            "target_branch": self._cfg.project.fork_from,
            "order_by": "updated_at",
            "sort": "desc",
            "per_page": str(gitlab_http.PER_PAGE),
            "page": str(page),
        }
        reply = gitlab_http.get(conn, token, self._mrs(), query=query)
        if not isinstance(reply, list):
            raise _refused()
        return reply

    @staticmethod
    def _merged_source(row: object) -> str | None:
        """The source branch of a row that counts, else None: a plain branch of the project itself, no fork's."""
        if not isinstance(row, dict):
            return None
        source = _positive(row.get("source_project_id"))
        branch = row.get("source_branch")
        if source is None or source != _positive(row.get("target_project_id")):
            return None
        return branch if gitlab_merge.plain_branch(branch) else None

    def merged_branches(self, wt: Path, limit: int) -> set[str]:
        """Of the first `limit` rows (1 to 200), the branches that count. `gitlab_http.pages` isn't used: it refuses a
        project with more than ten pages."""
        wanted = max(1, min(limit, 2 * gitlab_http.PER_PAGE))
        with self._session() as (conn, token):
            rows = self._merged_page(conn, token, 1)
            if len(rows) == gitlab_http.PER_PAGE and wanted > len(rows):
                rows += self._merged_page(conn, token, 2)
        return {branch for row in rows[:wanted] if (branch := self._merged_source(row)) is not None}

    def branch_merged(self, wt: Path, branch: str) -> bool:
        if not gitlab_merge.plain_branch(branch):
            return False
        with self._session() as (conn, token):
            rows = self._merged_page(conn, token, 1, branch)
        return any(self._merged_source(row) == branch for row in rows)

    # ------------------------------------------------------------------ merging

    def merge(
        self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str, *, transition: bool = False
    ) -> None:
        """Merge the merge request at exactly `sha` and return only when GitLab says `merged`. `transition` is ignored.
        Bad input is a `ValueError` before any token read or request."""
        if method not in auto_merge.MERGE_METHODS:
            raise ValueError("unknown merge method")
        if not isinstance(sha, str) or _SHA.fullmatch(sha) is None:
            raise ValueError("sha is not a commit")
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise ValueError("number is not a merge request number")
        if not isinstance(title, str) or not isinstance(trailer, str):
            raise ValueError("title and trailer must be text")
        iid, sha = self._iid(url), sha.lower()

        mr = self._unlocked(iid, self._judged(iid))
        self._still_open(mr, sha)
        try:
            project = self._project_settings()
        except HostError as exc:
            raise MergeSkipped("unknown", f"the project's settings could not be read: {exc}") from None
        misfit = gitlab_merge.settings_misfit(project, method) or gitlab_merge.squash_misfit(mr, method)
        if misfit is not None:
            raise MergeSkipped(*misfit)

        body = gitlab_merge.merge_body(project, method, sha, gitlab_merge.merge_message(title, number, trailer))
        reply: object = None
        error: gitlab_http.GitLabError | None = None
        with self._session() as (conn, token):
            try:
                reply = gitlab_http.send(conn, token, "PUT", self._mrs(str(iid), "merge"), body)
            except gitlab_http.GitLabError as exc:
                error = exc  # caught in the session: this call's 401 says nothing about the token

        if error is None:
            if isinstance(reply, dict) and _positive(reply.get("iid")) == iid and reply.get("state") == "merged":
                return
            self._await_merged(iid, sha)
        elif error.kind in ("server", "network") or (error.kind == "refused" and error.status is None):
            self._unclear_answer(iid, sha, method, error)
        else:
            mr = self._judged_or_none(iid)
            self._refusal(sha, method, error, None if mr is None else self._unlocked(iid, mr))

    def _judged(self, iid: int) -> dict:
        """Merge request `iid`, with a state GitLab documents and its head lower-cased; anything else is a failed
        read."""
        with self._session() as (conn, token):
            mr = self._read(conn, token, iid)
        state = mr.get("state")
        if not isinstance(state, str) or state not in _STATE:
            raise _refused()
        return {**mr, "sha": _sha(mr.get("sha"))}

    def _judged_or_none(self, iid: int) -> dict | None:
        try:
            return self._judged(iid)
        except HostError:
            return None

    def _project_settings(self) -> object:
        with self._session() as (conn, token):
            return gitlab_http.get(conn, token, ["projects", self._project()])

    @staticmethod
    def _still_open(mr: dict, sha: str) -> None:
        """Raise when a person has merged or closed the merge request, or its head is no longer `sha`."""
        if mr["state"] in ("merged", "closed"):
            raise MergeSkipped("closed", _STATE[mr["state"]])
        if mr["sha"] != sha:
            raise HostError(HEAD_MOVED)

    def _later_reads(self, iid: int) -> Iterator[dict]:
        """The merge request, read every `ci.poll_s` seconds; a failed read is left out. After `ci.timeout_min` minutes
        it is a `MergeTimeout`, with nothing to withdraw."""
        poll = float(self._cfg.ci.get("poll_s", 0) or 0)
        deadline = time.monotonic() + float(self._cfg.ci.get("timeout_min", 0) or 0) * 60
        while True:
            time.sleep(poll)
            mr = self._judged_or_none(iid)
            if mr is not None:
                yield mr
            if time.monotonic() >= deadline:
                raise MergeTimeout(MERGE_TIMEOUT, False)

    def _unlocked(self, iid: int, mr: dict) -> dict:
        """`mr`, or while it is `locked` (GitLab is already merging) the first later read that shows another state."""
        if mr["state"] != "locked":
            return mr
        return next(later for later in self._later_reads(iid) if later["state"] != "locked")

    def _await_merged(self, iid: int, sha: str) -> None:
        for mr in self._later_reads(iid):
            if mr["state"] == "merged":
                return
            self._still_open(mr, sha)

    def _unclear_answer(self, iid: int, sha: str, method: str, error: gitlab_http.GitLabError) -> None:
        """Nobody knows whether GitLab merged, so the merge request is read once. That read is the refusal's too: a
        second one could find the run's own merge and take it for a person's."""
        mr = self._judged_or_none(iid)
        state = None if mr is None else mr["state"]
        if state == "locked":
            self._await_merged(iid, sha)
        elif state != "merged":
            self._refusal(sha, method, error, mr)

    def _refusal(self, sha: str, method: str, error: gitlab_http.GitLabError, mr: dict | None) -> NoReturn:
        """Why GitLab did not merge (D2), by the merge request as it is now (None: it can't be read) and the project's
        settings. The first cause that holds decides."""
        if mr is not None:
            self._still_open(mr, sha)
        try:
            project = self._project_settings()
        except HostError:
            project = None
        for misfit in (gitlab_merge.settings_misfit(project, method), gitlab_merge.squash_misfit(mr, method)):
            if misfit is not None and misfit.reason != "unknown":
                raise MergeSkipped(*misfit)
        if mr is None and error.status == 409:
            raise HostError(HEAD_MOVED)
        if mr is not None and error.status == 401:
            raise HostError(MAY_NOT_MERGE.format(branch=self._cfg.project.fork_from))
        if error.status in (405, 422):
            raise HostError(NOT_NOW)
        raise error

def forge_for(repo: Path, cfg: Config) -> GitLabForge:
    """A new `GitLabForge`: no process, file, `origin`, token or request."""
    return GitLabForge(repo, cfg)
