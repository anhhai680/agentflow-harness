"""The pure rules of GitLab merge requests: the merge-state words of one reply (issue-280, C3 and Design §3), and how
pipelines, jobs, commit statuses and logs read as checks (issue-281, Design §1-§4 and §6-§8). No I/O. `merge_state`
never raises, whatever the reply holds; the `parse_*` functions raise `HostError` for a wrong shape, and nothing else
here raises."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from typing import NamedTuple

from agentflow.forge import Check, HostError, ManualJob

_UNKNOWN = ("UNKNOWN", "UNKNOWN")
_DIRTY = ("CONFLICTING", "DIRTY")
_BLOCKED = ("MERGEABLE", "BLOCKED")
_BY_STATUS: dict[str, tuple[str, str]] = {
    "conflict": _DIRTY,
    "mergeable": ("MERGEABLE", "CLEAN"),
    "need_rebase": ("MERGEABLE", "BEHIND"),
    "draft_status": ("MERGEABLE", "DRAFT"),
    "ci_still_running": ("MERGEABLE", "PENDING"),
    **dict.fromkeys(
        ("not_approved", "discussions_not_resolved", "requested_changes", "merge_request_blocked",
         "status_checks_must_pass", "commits_status", "jira_association_missing", "merge_time",
         "security_policy_pipeline_check", "security_policy_violations", "locked_paths", "locked_lfs_files",
         "title_regex"),
        _BLOCKED,
    ),
}
_PIPELINE_PENDING = ("created", "waiting_for_resource", "preparing", "pending", "running", "scheduled")

CHILDREN_MAX = 20
_NAME_MAX = 200  # as `ci_evidence` cuts a name
_STATUS_LINK_MAX = 500
_EVIDENCE_LINK_MAX = 200  # `ci_evidence` cuts a link there, and a cut link could name another job
_SHA = re.compile(r"[0-9a-fA-F]{40}")
_HANDLE = re.compile(r"/-/(?:jobs/([1-9][0-9]*)|pipelines/([1-9][0-9]*)(?:#trigger-([1-9][0-9]*))?)")
_BUCKETS = {"success": "pass", "failed": "fail", "canceled": "cancel", "skipped": "skipping", "manual": "pending"}
_FINISHED = ("success", "failed", "canceled", "skipped")
_COMMIT_STATUSES = ("pending", "running", *_FINISHED)
# No repetition is nested and no class can run past the start of the next match, so a hostile log costs linear time.
_LOG_NOISE = re.compile(
    r"section_(?:start|end):[0-9]+:[\w.-]*(?:\[[^\[\]\r\n]*\])?\r?"  # GitLab's section markers
    r"|\x1b\][^\x07\x1b\r\n]*(?:\x07|\x1b\\)"  # OSC, such as a window title
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # colour and cursor codes
    r"|\x1b[()][0-9A-Za-z]"  # a character set
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]"  # other control characters, but not tab, newline or return
)


class Pipeline(NamedTuple):
    id: int
    sha: str
    status: str


class Row(NamedTuple):
    """A job, a trigger job or a commit status."""

    id: int
    name: str
    status: str
    allow_failure: bool
    link: str
    child: int | None = None
    trigger: bool = False


class Child(NamedTuple):
    """A child pipeline that was found in this project."""

    id: int
    status: str
    jobs: tuple[Row, ...]


def merge_state(mr: Mapping[str, object]) -> tuple[str, str]:
    """The `mergeable` and `merge_state` words of `forge.MergeState` for one reply. It reads `has_conflicts`,
    `detailed_merge_status` and `head_pipeline.status`; a missing or wrong value counts as unknown."""
    if mr.get("has_conflicts") is True:
        return _DIRTY
    status = mr.get("detailed_merge_status")
    if not isinstance(status, str):
        return _UNKNOWN
    if status != "ci_must_pass":
        return _BY_STATUS.get(status, _UNKNOWN)
    pipeline = mr.get("head_pipeline")
    word = pipeline.get("status") if isinstance(pipeline, Mapping) else None
    if word == "failed":
        return ("MERGEABLE", "FAILING")
    return ("MERGEABLE", "PENDING") if word in _PIPELINE_PENDING else _BLOCKED


def clean_name(value: object) -> str:
    """A job's name without its unprintable characters, cut to 200; "" for anything that is not text."""
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable())[:_NAME_MAX]


def _wrong(what: str) -> HostError:
    return HostError(f"GitLab's reply has {what}")


def _object(reply: object, kind: str) -> Mapping[str, object]:
    if not isinstance(reply, Mapping):
        raise _wrong(f"a {kind} that is not an object")
    return reply


def _objects(replies: object, kind: str) -> list[Mapping[str, object]]:
    if not isinstance(replies, (list, tuple)):
        raise _wrong(f"no list of {kind}s")
    return [_object(reply, kind) for reply in replies]


def _id(value: object, kind: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise _wrong(f"a {kind} without a usable id")
    return value


def _word(reply: Mapping[str, object], kind: str) -> str:
    status = reply.get("status")
    if not isinstance(status, str):
        raise _wrong(f"a {kind} without a status")
    return status


def _row(reply: Mapping[str, object], kind: str) -> Row:
    """The fields every row has; the caller adds the link. Only `true` lets a job fail."""
    ident = _id(reply.get("id"), kind)
    name = clean_name(reply.get("name"))
    if not name:
        raise _wrong(f"a {kind} without a name")
    return Row(ident, name, _word(reply, kind), reply.get("allow_failure") is True, "")


def parse_pipeline(reply: object, *, wanted: int | None = None) -> Pipeline:
    """One pipeline object. `wanted` is the id it was asked for by, which it then has to carry."""
    data = _object(reply, "pipeline")
    ident = _id(data.get("id"), "pipeline")
    if wanted is not None and ident != wanted:
        raise _wrong("another pipeline than the one asked for")
    sha = data.get("sha")
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise _wrong("a pipeline without a usable sha")
    return Pipeline(ident, sha, _word(data, "pipeline"))


def parse_jobs(replies: Sequence[object], project_url: str, *, triggers_of: int | None = None) -> list[Row]:
    """The jobs of a pipeline, or with `triggers_of` (that pipeline's id) its trigger jobs and their children."""
    rows = []
    for reply in _objects(replies, "job"):
        row = _row(reply, "job")
        if triggers_of is None:
            rows.append(row._replace(link=f"{project_url}/-/jobs/{row.id}"))
            continue
        if "downstream_pipeline" not in reply:
            raise _wrong("a trigger job without its downstream pipeline")
        downstream = reply["downstream_pipeline"]
        child = None
        if downstream is not None:
            child = _id(_object(downstream, "child pipeline").get("id"), "child pipeline")
        link = f"{pipeline_link(project_url, triggers_of)}#trigger-{row.id}"
        rows.append(row._replace(link=link, child=child, trigger=True))
    return rows


def _status_link(project_url: str, value: object) -> str:
    """A status's `target_url`, which is only ever shown: plain `https`, printable, short, and never a link that reads
    as one of this project's jobs or pipelines."""
    if not isinstance(value, str) or not value.startswith("https://") or len(value) > _STATUS_LINK_MAX:
        return ""
    if not all(ch.isprintable() and not ch.isspace() for ch in value):
        return ""
    return "" if handle(project_url, value) else value


def parse_statuses(replies: Sequence[object], project_url: str, known: Collection[int]) -> list[Row]:
    """The commit statuses that outside tools posted: without those of the `known` job ids and those whose status is
    not one a commit status has."""
    rows = []
    for reply in _objects(replies, "commit status"):
        row = _row(reply, "commit status")
        if row.id not in known and row.status in _COMMIT_STATUSES:
            rows.append(row._replace(link=_status_link(project_url, reply.get("target_url"))))
    return rows


def bucket(status: object, allow_failure: bool) -> str:
    """The `forge.Check` bucket of a job status. A word this code does not know is `pending`, never a pass."""
    word = _BUCKETS.get(status, "pending") if isinstance(status, str) else "pending"
    if allow_failure and (status == "failed" or status == "manual"):
        return "skipping"
    return word


def tied(mr_sha: str, pipeline_sha: str, parents: Collection[str] | None) -> bool:
    """Whether a pipeline tested the merge request's commit: it ran on that commit, or on one that has it as a parent
    (a merged results pipeline). `parents` is None when the commit's parents are not known."""
    return pipeline_sha == mr_sha or (parents is not None and mr_sha in parents)


def _unstarted(row: Row) -> bool:
    """A manual job nobody has started. A `manual` trigger job that already has a child was started."""
    return row.status == "manual" and row.child is None


def _blocked(child: Child) -> bool:
    """Whether only a person can move a child pipeline on."""
    return (child.status == "manual"
            and any(_unstarted(job) and not job.allow_failure for job in child.jobs)
            and all(_unstarted(job) or job.status in (*_FINISHED, "created") for job in child.jobs))


def children_to_read(rows: Sequence[Row], statuses: Sequence[Row]) -> list[Row]:
    """The trigger jobs whose child pipeline has to be read: each started manual one, and each other unfinished one
    when nothing else is active. A trigger with a child is not itself activity: its child says whether it moves."""
    idle = (*_FINISHED, "created", "manual")
    active = any(row.status not in idle for row in (*rows, *statuses) if not (row.trigger and row.child is not None))
    return [row for row in rows
            if row.trigger and row.child is not None
            and (row.status == "manual" or (row.status not in _FINISHED and not active))][:CHILDREN_MAX]


def _manual(pipeline: int, job: Row, trigger: str = "") -> ManualJob:
    return ManualJob(pipeline, job.id, job.name, not job.allow_failure, trigger)


def _check(row: Row, status: str, manual: tuple[ManualJob, ...] = ()) -> Check:
    return Check(row.name, bucket(status, row.allow_failure), row.link, manual=manual,
                 allowed=status == "failed" and row.allow_failure)


def status_checks(statuses: Sequence[Row]) -> list[Check]:
    return [_check(row, row.status) for row in statuses]


def job_checks(project_url: str, pipeline: Pipeline, rows: Sequence[Row], statuses: Sequence[Row],
               children: Mapping[int, Child]) -> list[Check]:
    """The checks of a tied head pipeline: one per job, trigger job and commit status, then the `pipeline` check when
    every one of those is good but the pipeline is not. `children` is keyed by trigger job id. Pending checks are
    `held` when a person has to act and nothing else moves."""
    checks: list[Check] = []
    needs_person = blocked_child = moving = False
    for row in rows:
        status, manual, blocked = row.status, (), False
        if _unstarted(row):
            manual = (_manual(pipeline.id, row),)
        elif row.trigger and row.child is not None and row.status not in _FINISHED:
            child = children.get(row.id)
            if child is not None:
                if row.status == "manual":
                    status = child.status
                if _blocked(child):
                    blocked = True
                    manual = tuple(_manual(child.id, job, row.name) for job in child.jobs if _unstarted(job))
        checks.append(_check(row, status, manual))
        if blocked:
            blocked_child = True
        elif _unstarted(row):
            needs_person = needs_person or not row.allow_failure
        elif status not in (*_FINISHED, "created"):
            moving = True
    moving = moving or any(row.status not in _FINISHED for row in statuses)
    checks += status_checks(statuses)
    if pipeline.status not in ("success", "skipped") and all(c.bucket in ("pass", "skipping") for c in checks):
        checks.append(Check("pipeline", bucket(pipeline.status, False), pipeline_link(project_url, pipeline.id)))
    waits = pipeline.status == "manual" or (blocked_child and pipeline.status == "running")
    if (needs_person or blocked_child) and waits and not moving:
        checks = [replace(check, held=True) if check.bucket == "pending" else check for check in checks]
    return checks


def evidence_rows(rows: Sequence[Row]) -> list[dict]:
    """The `check_runs` rows `ci_evidence.judge` reads: a finished job is `completed`, any other one is pending."""
    return [{"id": row.id, "name": row.name,
             "status": "completed" if row.status in _FINISHED else row.status,
             "conclusion": row.status if row.status in _FINISHED else None,
             "app": "gitlab-ci",
             "url": row.link if len(row.link) <= _EVIDENCE_LINK_MAX else ""}
            for row in rows]


def pipeline_link(project_url: str, pipeline: int) -> str:
    return f"{project_url}/-/pipelines/{pipeline}"


def handle(project_url: str, link: str) -> str | None:
    """`job_of`'s answer: `<id>`, `trigger-<job id>` or `pipeline-<id>` for a link built above for this project, and
    None for any other text."""
    if not link.startswith(project_url):
        return None
    found = _HANDLE.fullmatch(link, len(project_url))
    if found is None:
        return None
    job, pipeline, trigger = found.groups()
    if job:
        return job
    return f"trigger-{trigger}" if trigger else f"pipeline-{pipeline}"


def clean_log(text: str) -> str:
    """A job log without colour and cursor codes, section markers, other control characters and the text a carriage
    return wrote over."""
    lines = _LOG_NOISE.sub("", text).split("\n")
    return "\n".join(line.rstrip("\r").rpartition("\r")[2] for line in lines)


def seen_failure(seen: Sequence[ManualJob], pipeline: int, rows: Sequence[Row]) -> tuple[ManualJob, str] | None:
    """The first seen manual job of `pipeline` that has now failed or was cancelled, with the words for which. A retry
    gives a job a new id, so the name is what matches."""
    for job in seen:
        if job.pipeline != pipeline:
            continue
        statuses = [row.status for row in rows if row.name == job.name]
        if "failed" in statuses:
            return job, "failed"
        if "canceled" in statuses:
            return job, "was cancelled"
    return None
