"""A GitLab merge request's pipeline: read as checks, its failed logs, and its retry (issue-281, C3-C6 and C12,
Design §1-§4 and §6-§8).

Everything is asked through `Calls`, which the forge binds to this repository's project: no path here can name another
one, and there is no call that starts a single job. This module imports no client, not even for types, so a 404 and a
redirect are told by the error's `kind`. `gitlab_checks` judges the shape of each reply and what it means."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import NamedTuple

from agentflow import gitlab_checks
from agentflow.forge import Check, ChecksNotReady, CommitChecks, HostError, ManualJob, ManualJobFailed

_CUT = "(This log was cut: its end is missing.)"
_CHILD_LOGS_MAX = 10
_SUFFIX_MAX = 80  # "/-/pipelines/<19 digits>#trigger-<19 digits>" is 60 characters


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


def _triggers(calls: Calls, project_url: str, pipeline: int) -> list[gitlab_checks.Row]:
    try:
        triggers = calls.pages(["pipelines", str(pipeline), "trigger_jobs"])
    except HostError as error:
        if not _missing(error):
            raise
        triggers = calls.pages(["pipelines", str(pipeline), "bridges"])  # an older GitLab's name for them
    return gitlab_checks.parse_jobs(triggers, project_url, triggers_of=pipeline)


def _rows(calls: Calls, project_url: str, pipeline: int) -> list[gitlab_checks.Row]:
    """The jobs of a pipeline, then its trigger jobs."""
    return _jobs(calls, project_url, pipeline) + _triggers(calls, project_url, pipeline)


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


# -- logs -------------------------------------------------------------------------------------------------------------


def handle(project_url: str, link: str) -> str | None:
    """`gitlab_checks.handle`, but None for a link longer than any that is built, whose number `int` may refuse."""
    return gitlab_checks.handle(project_url, link) if len(link) <= len(project_url) + _SUFFIX_MAX else None


def no_log(why: object) -> str:
    """The one line that stands for a log that can't be read."""
    return f"(GitLab could not give this log: {why})"


class _Unread(Exception):
    """A read that gave no log. Its text is what a report shows in the log's place."""


def _parent(link: str) -> int:
    """The pipeline of a trigger job's link."""
    return int(link.rpartition("#")[0].rpartition("/")[2])


def _trigger(calls: Calls, project_url: str, parent: int, job: int) -> tuple[gitlab_checks.Row | None,
                                                                             gitlab_checks.Child | None]:
    """A trigger job of `parent`, and its child pipeline when this project has it."""
    row = next((one for one in _triggers(calls, project_url, parent) if one.id == job), None)
    child = None if row is None or row.child is None else _child(calls, project_url, row.child)
    return row, child


def _last(rows: list[str], count: int) -> list[str]:
    return rows[max(len(rows) - count, 0):]


def _job_log(calls: Calls, job: int, link: str, lines: int, *, whole: bool) -> str:
    """The cleaned end of a job's log in at most `lines` lines; with `whole`, a log that was read to its end is not cut.
    A cut log's note is one of those lines, so that it stays when only the last `lines` of a report are kept.
    `_Unread` for a log that can't be read or is blank."""
    try:
        text, ended = calls.trace(job)
    except HostError as error:
        if getattr(error, "kind", "") != "moved":  # the project answered, so a redirect here leads to the stored log
            raise _Unread(no_log(error)) from None
        why = f"GitLab keeps this log in object storage, which agentflow does not read: {link}"
        raise _Unread(no_log(why)) from None
    text = gitlab_checks.clean_log(text)
    note = [] if ended else [_CUT]
    shown = text if ended and whole else "\n".join(note + _last(text.splitlines(), max(lines - len(note), 0)))
    if not text.strip():
        raise _Unread(shown)
    return shown


def _child_logs(calls: Calls, project_url: str, job: int, link: str, lines: int, *, partial: bool) -> str:
    """The logs of the failed jobs of a trigger job's child, one level deep, sharing `lines` evenly. With `partial`, a
    job's log that can't be read is one line in its section; without it, that is `_Unread`."""
    parent = _parent(link)
    _, child = _trigger(calls, project_url, parent, job)
    if child is None:
        see = gitlab_checks.pipeline_link(project_url, parent)
        raise _Unread(f"(agentflow reads no log of this child pipeline; see the pipeline: {see})")
    failed = [one for one in child.jobs if one.status == "failed" and not one.allow_failure][:_CHILD_LOGS_MAX]
    if not failed:
        raise _Unread(f"(No job of the child pipeline failed: {gitlab_checks.pipeline_link(project_url, child.id)})")
    share = max(lines // len(failed) - 1, 0)  # one line of each share is its heading
    parts = []
    for one in failed:
        parts.append(f"## {one.name}")
        try:
            log = _job_log(calls, one.id, one.link, share, whole=False)
        except _Unread as unread:
            if not partial:
                raise
            log = str(unread)
        if log:
            parts.append(log)
    return "\n".join(parts)


def _yaml_error(calls: Calls, pipeline: int) -> str:
    reply = calls.get(["pipelines", str(pipeline)])
    gitlab_checks.parse_pipeline(reply, wanted=pipeline)
    errors = reply.get("yaml_errors")
    text = gitlab_checks.clean_log(errors).strip() if isinstance(errors, str) else ""
    if not text:
        raise _Unread("(GitLab gives no reason for this pipeline's status.)")
    return text


def _read_log(calls: Calls, project_url: str, handle: str, link: str, lines: int, *, partial: bool) -> str:
    """The log of a failed check, from its `handle` and `link`; `_Unread` or `HostError` when there is none to give."""
    kind, _, number = handle.rpartition("-")
    if not number:
        raise _Unread(no_log("agentflow knows no log for this check"))
    if kind == "trigger":
        return _child_logs(calls, project_url, int(number), link, lines, partial=partial)
    if kind == "pipeline":
        return _yaml_error(calls, int(number))
    return _job_log(calls, int(number), link, lines, whole=True)


def failed_log(calls: Calls, project_url: str, handle: str, link: str, lines: int) -> str:
    """The log of a failed check. It never raises: what can't be read is one line."""
    try:
        return _read_log(calls, project_url, handle, link, lines, partial=True)
    except _Unread as unread:
        return str(unread)
    except HostError as error:
        return no_log(error)


def early_log(calls: Calls, project_url: str, handle: str, link: str, lines: int) -> str | None:
    """`failed_log`'s text, or None when any part of it can't be read or is blank. It never raises."""
    try:
        return _read_log(calls, project_url, handle, link, lines, partial=False)
    except (_Unread, HostError):
        return None


# -- the retry --------------------------------------------------------------------------------------------------------


def _job_pipeline(calls: Calls, job: int) -> int:
    reply = calls.get(["jobs", str(job)])
    if not isinstance(reply, Mapping) or type(reply.get("id")) is not int or reply["id"] != job:
        raise _wrong("no such job")
    pipeline = reply.get("pipeline")
    ident = pipeline.get("id") if isinstance(pipeline, Mapping) else None
    if type(ident) is not int or ident <= 0:
        raise _wrong("a job without its pipeline")
    return ident


def _as_checked(row: gitlab_checks.Row, child: gitlab_checks.Child | None) -> gitlab_checks.Row:
    """A started manual trigger keeps the status `manual`; `checks` shows its child's, and so does the retry."""
    return row._replace(status=child.status) if row.status == "manual" and child is not None else row


def _retried_rows(calls: Calls, project_url: str, pipeline: int,
                  seen: Sequence[ManualJob]) -> list[gitlab_checks.Row]:
    """The rows of a pipeline that would be retried. A child is read only for a manual trigger that was seen."""
    names = {job.name for job in seen if job.pipeline == pipeline}
    rows = []
    for row in _rows(calls, project_url, pipeline):
        if row.name in names and row.status == "manual" and row.child is not None:
            row = _as_checked(row, _child(calls, project_url, row.child))
        rows.append(row)
    return rows


def _refuse_seen(seen: Sequence[ManualJob], pipeline: int, rows: Sequence[gitlab_checks.Row]) -> None:
    found = gitlab_checks.seen_failure(seen, pipeline, rows)
    if found is not None:
        job, word = found
        raise ManualJobFailed(f"The manual job `{job.name}` {word} after a person started it. Retrying the pipeline "
                              "could start it again, so agentflow did not.", job)


def rerun(calls: Calls, project_url: str, checks: Sequence[Check], seen: Sequence[ManualJob]) -> None:
    """Retry the pipelines of the failed `checks`, each once: child pipelines first, then by id. Only the links are
    read. Every pipeline is read and held against `seen` before the first retry, and `ManualJobFailed` sends none."""
    own: set[int] = set()
    children: dict[int, tuple[gitlab_checks.Row, ...]] = {}
    for link in dict.fromkeys(check.link for check in checks):
        kind, _, number = (handle(project_url, link) or "").rpartition("-")
        if not number or kind == "pipeline":
            continue
        if kind != "trigger":
            own.add(_job_pipeline(calls, int(number)))
            continue
        parent = _parent(link)
        row, child = _trigger(calls, project_url, parent, int(number))
        if child is None:
            own.add(parent)
        else:
            _refuse_seen(seen, parent, [_as_checked(row, child)])
            children[child.id] = child.jobs
    for ident in sorted(children):
        _refuse_seen(seen, ident, children[ident])
    parents = sorted(own - children.keys())
    for ident in parents:
        _refuse_seen(seen, ident, _retried_rows(calls, project_url, ident, seen))
    for ident in (*sorted(children), *parents):
        calls.retry(ident)
