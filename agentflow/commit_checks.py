"""What the runner knows about its own commits, so it commits and pushes only on top of them.

`runner_head` is the last `HEAD` the runner recorded for a run: the worktree's base, a step's start (taken
after the guards checked the step before it), a rebase it made, or a commit it made. `gitops.commit` gets
it as `expected_head`, so code a gate or a test command ran cannot slip a commit under the runner's.
`foreign_commits` lists the commits between the base and `HEAD` the runner did not make, or whose message
carries a rejected trailer; `finish` pushes only when there are none. The target branch brought in by
`finish` (a `base_synced` event: the merge commit is the runner's, `target` is the tip it brought in) is not
the runner's to vouch for: commits already on it are left out.
A person's constraint override (`constraint_approved`, written by `constraint.write`) is a runner commit too, and the
one commit whose message may carry `guardrails.constraint_override.trailer`: that trailer's rejection is dropped for its
sha alone, and every other rejected trailer, on it or on any other commit, still counts.
A runner write to the backlog file (`backlog_updated`, made by `backlog_writes.write`) is a runner commit too.
A person's commits, accepted by name (`commits_accepted`: `sha` the `HEAD` they were accepted at, `commits` the
accepted shas, `target` the target-branch tip a merge of theirs brought in), count as recorded: each of `commits` is
left off the "not made by the runner" list, wherever it sits, and `target` is left out as a `base_synced` one is. Their
messages are still checked for rejected trailers.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from agentflow.config import Config
from agentflow.gitops import GitError, _git_or_raise, commits_between
from agentflow.guards import check_message
from agentflow.state import Run

RUNNER_COMMITS = ("step_committed", "task_committed", "decision_recorded", "module_added", "base_synced",
                  "constraint_approved", "backlog_updated", "head_adopted", "commits_accepted")
HEAD_FIELDS = {"run_updated": "base_sha", "step_started": "start_head", "step_rebased": "start_head",
               **{etype: "sha" for etype in RUNNER_COMMITS}}
TARGET_EVENTS = ("base_synced", "commits_accepted")  # their `target` is the target branch's, not the run's

__all__ = ["accepted", "foreign_commits", "runner_commits", "runner_head", "unrecorded"]


def runner_head(run: Run) -> str | None:
    """The last `HEAD` the runner recorded for `run`, or None when it recorded none."""
    found = None
    for event in run.events.read():
        field = HEAD_FIELDS.get(event["type"])
        if field and event.get(field):
            found = str(event[field])
    return found


def accepted(events: list[dict]) -> list[dict]:
    """The `commits_accepted` events, in order."""
    return [e for e in events if e["type"] == "commits_accepted"]


def runner_commits(run: Run) -> set[str]:
    """Every sha the run recorded: the runner's commits, and a person's accepted ones."""
    events = run.events.read()
    ours = {str(e["sha"]) for e in events if e["type"] in RUNNER_COMMITS and e.get("sha")}
    return ours | {str(sha) for e in accepted(events) for sha in e.get("commits") or []}


def _targets(events: list[dict]) -> list[str]:
    return [str(e["target"]) for e in events if e["type"] in TARGET_EVENTS and e.get("target")]


def unrecorded(run: Run, worktree: Path, base: str, exclude: Sequence[str] = ()) -> list[str]:
    """The full shas in `base..HEAD` that are neither a runner commit nor accepted, leaving out every recorded target
    and `exclude`. Raises `GitError` when git cannot list them."""
    ours = runner_commits(run)
    between = commits_between(Path(worktree), base, exclude=[*_targets(run.events.read()), *exclude])
    return [sha for sha in between if sha not in ours]


def foreign_commits(run: Run, cfg: Config, worktree: Path, base: str) -> list[str]:
    """One line per commit in `base..HEAD` the runner did not record, or whose message carries a rejected
    trailer; the constraint trailer is not one on a commit a `constraint_approved` recorded. Raises `GitError` when
    git cannot list them."""
    events = run.events.read()
    foreign = set(unrecorded(run, worktree, base))
    overrides = {str(e["sha"]) for e in events if e["type"] == "constraint_approved" and e.get("sha")}
    trailer = cfg.guardrails.constraint_trailer
    lines = []
    for sha in commits_between(Path(worktree), base, exclude=_targets(events)):
        why = []
        if sha in foreign:
            why.append("not made by the runner")
        try:
            message = _git_or_raise(Path(worktree), "log", "-1", "--format=%B", sha)
        except GitError as exc:
            why.append(f"its message cannot be read: {exc}")
            message = ""
        rejected = [v for v in check_message(cfg, message)
                    if not (trailer and sha in overrides and v.detail == trailer)]
        if rejected:
            why.append("rejected trailer " + ", ".join(v.detail for v in rejected))
        if why:
            lines.append(f"{sha[:12]}: {'; '.join(why)}")
    return lines
