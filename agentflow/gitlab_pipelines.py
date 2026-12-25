"""A GitLab merge request's pipeline read as checks (issue-281, C3, C4 and C12, Design §1-§4 and §8).

Everything is asked through `Calls`, which the forge binds to this repository's project: no path here can name another
one, and there is no call that starts a single job. This module imports no client, not even for types, so a 404 is told
by the error's `kind`. `gitlab_checks` judges the shape of each reply and what it means."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import NamedTuple

from agentflow import gitlab_checks
from agentflow.forge import Check, ChecksNotReady, CommitChecks, HostError


class Calls(NamedTuple):
    get: Callable[[Sequence[str]], object]  # a path below projects/<project>
    pages: Callable[[Sequence[str]], list[object]]
    trace: Callable[[int], tuple[str, bool]]  # a job id
    retry: Callable[[int], None]  # a pipeline id; the only write


class _Head(NamedTuple):
    sha: str  # the merge request's commit
    pipeline: gitlab_checks.Pipeline | None


def _wrong(what: str) -> HostError:
    return HostError(f"GitLab's reply has {what}")


def _missing(error: HostError) -> bool:
    return getattr(error, "kind", "") == "not_found"


def _sha(value: object) -> str:
    if not isinstance(value, str) or len(value) != 40 or not set(value) <= set("0123456789abcdefABCDEF"):
        raise _wrong("a commit without a usable sha")
    return value.lower()


def _head(calls: Calls, iid: int) -> _Head:
    """The merge request's commit and its head pipeline."""
    mr = calls.get(["merge_requests", str(iid)])
    if not isinstance(mr, Mapping) or type(mr.get("iid")) is not int or mr["iid"] != iid:
        raise _wrong("no such merge request")
    if "head_pipeline" not in mr:
        raise _wrong("a merge request without its head pipeline")
    sha = _sha(mr.get("sha"))
    if mr["head_pipeline"] is None:
        return _Head(sha, None)
    pipeline = gitlab_checks.parse_pipeline(mr["head_pipeline"])
    return _Head(sha, pipeline._replace(sha=pipeline.sha.lower()))


def _tied(calls: Calls, sha: str, pipeline: gitlab_checks.Pipeline) -> bool:
    """Whether the pipeline tested `sha`. The parents of its commit are read only when it ran on another one."""
    if pipeline.sha == sha:
        return True
    try:
        commit = calls.get(["repository", "commits", pipeline.sha])
    except HostError as error:
        if not _missing(error):
            raise
        return gitlab_checks.tied(sha, pipeline.sha, None)
    parents = commit.get("parent_ids") if isinstance(commit, Mapping) else None
    if not isinstance(parents, list):
        raise _wrong("a commit without its parents")
    return gitlab_checks.tied(sha, pipeline.sha, [_sha(parent) for parent in parents])


def _jobs(calls: Calls, project_url: str, pipeline: int) -> list[gitlab_checks.Row]:
    return gitlab_checks.parse_jobs(calls.pages(["pipelines", str(pipeline), "jobs"]), project_url)


def _rows(calls: Calls, project_url: str, pipeline: int) -> list[gitlab_checks.Row]:
    """The jobs of a pipeline, then its trigger jobs."""
    jobs = _jobs(calls, project_url, pipeline)
    try:
        triggers = calls.pages(["pipelines", str(pipeline), "trigger_jobs"])
    except HostError as error:
        if not _missing(error):
            raise
        triggers = calls.pages(["pipelines", str(pipeline), "bridges"])  # an older GitLab's name for them
    return jobs + gitlab_checks.parse_jobs(triggers, project_url, triggers_of=pipeline)


def _statuses(calls: Calls, project_url: str, sha: str, known: Collection[int] = ()) -> list[gitlab_checks.Row]:
    replies = calls.pages(["repository", "commits", sha, "statuses"])
    return gitlab_checks.parse_statuses(replies, project_url, known)


def _child(calls: Calls, project_url: str, pipeline: int) -> gitlab_checks.Child | None:
    """A child pipeline and its jobs, or None when this project has no such pipeline. Its jobs are asked for only
    after the project has answered for the pipeline itself."""
    try:
        found = gitlab_checks.parse_pipeline(calls.get(["pipelines", str(pipeline)]), wanted=pipeline)
    except HostError as error:
        if not _missing(error):
            raise
        return None
    return gitlab_checks.Child(pipeline, found.status, tuple(_jobs(calls, project_url, pipeline)))


def checks(calls: Calls, project_url: str, iid: int) -> list[Check] | None:
    """The checks of merge request `iid`, or None with neither a pipeline nor a commit status. `ChecksNotReady` for a
    pipeline that doesn't count."""
    sha, pipeline = _head(calls, iid)
    if pipeline is None:
        return gitlab_checks.status_checks(_statuses(calls, project_url, sha)) or None
    if not _tied(calls, sha, pipeline):
        raise ChecksNotReady(f"GitLab's pipeline {pipeline.id} did not test the pushed commit {sha[:12]}")
    rows = _rows(calls, project_url, pipeline.id)
    if not rows and pipeline.status == "skipped":
        raise ChecksNotReady(f"GitLab's pipeline {pipeline.id} was skipped and has no jobs")
    statuses = _statuses(calls, project_url, sha, {row.id for row in rows})
    children = {}
    for trigger in gitlab_checks.children_to_read(rows, statuses):
        child = _child(calls, project_url, trigger.child)
        if child is not None:
            children[trigger.id] = child
    return gitlab_checks.job_checks(project_url, pipeline, rows, statuses, children)


def checks_at(calls: Calls, project_url: str, iid: int, sha: str) -> CommitChecks:
    """The evidence rows of commit `sha` (lower-cased), which only the merge request's own commit has: a merged results
    commit also has the target's commit as a parent, and that pipeline is not the target's."""
    head, pipeline = _head(calls, iid)
    if pipeline is None:
        return CommitChecks([], [])
    if head != sha or not _tied(calls, sha, pipeline):
        return CommitChecks([], [], (f"pipeline {pipeline.id}",))
    return CommitChecks(gitlab_checks.evidence_rows(_rows(calls, project_url, pipeline.id)), [])
