"""What a GitLab forge adds to the `ci` step's watch (issue-281, C8 and C12, Design §2 and §9), for `ci_lane.CILane`,
and the words the watch uses for each host. On another forge each method does nothing and answers with its empty
value."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentflow import forge as forges
from agentflow import integrations
from agentflow.flow_control import halted
from agentflow.hitl import raise_hitl
from agentflow.pr_ci_lines import _inline
from agentflow.repo_context import HOST_LABELS

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run

MANUAL_STOP = "ci_manual_job"  # only a person settles it (`config.NEVER_RESOLVED`, raised `human_only`)
# what the merge says on GitLab where the other hosts' words don't fit (issue-282, C8)
STATE_UNREAD = "{host}'s merge state could not be read: {error}"
STILL_RUNNING = "CI did not settle within {minutes} minutes: {host} still reports a running pipeline for {sha}."
FAILED_UNSEEN = "{host} says the pipeline of {sha} failed, but the CI watch finds nothing failed."
MERGE_LATE = "{url} did not complete within {minutes} minutes: {host} may still finish it."


def host_name(forge: str) -> str:
    """What the watch calls the host: a GitLab forge's own label, else `GitHub` (the texts there stay as they were)."""
    return HOST_LABELS[forge] if forge in integrations.GITLAB_KINDS else "GitHub"


def none_yet(forge: str, url: str) -> tuple[str, str]:
    """For a pull request with no check at all: what was missing, and the sentence after the minutes ("" elsewhere)."""
    if forge in integrations.GITLAB_KINDS:  # GitLab hides the pipeline from a token that may not view pipelines
        return (f"{host_name(forge)} reported no pipeline for {url}",
                "If the project has one, check that the token's role may see pipelines.")
    return f"{host_name(forge)} reported no checks for {url}", ""


def job_word(forge: str) -> str:
    """What a check with a log is on this forge."""
    if forge in integrations.GITLAB_KINDS:
        return "a GitLab job"
    return "an Azure Pipelines build" if forge == forges.AZURE_REPOS else "a GitHub Actions job"


def _seen_job(pipeline: object, row: object) -> forges.ManualJob | None:
    """A job of a `ci_manual_seen` event, or None for a row that is not one."""
    if not isinstance(row, dict):
        return None
    ident, name, required, trigger = (row.get(field) for field in ("id", "name", "required", "trigger"))
    if not (type(pipeline) is int and type(ident) is int and isinstance(name, str) and type(required) is bool
            and isinstance(trigger, str)):
        return None
    return forges.ManualJob(pipeline, ident, name, required, trigger)


def _manual_text(waiting: Sequence[tuple[forges.ManualJob, str]]) -> str:
    """The `ci_manual_job` stop's text: each job, the trigger job of a child's, and each waiting pipeline's link.
    `waiting` pairs a job with its check's link, which names the project the pipeline is in."""
    from agentflow.gitlab_checks import pipeline_link  # in the function: only a GitLab run imports it

    names, links = [], []
    for job, link in waiting:
        name = f"the manual job `{_inline(job.name)}`"
        if job.trigger:
            name += f" in the child pipeline of `{_inline(job.trigger)}`"
        names.append(name)
        links.append(pipeline_link(link.partition("/-/")[0], job.pipeline))
    names, links = list(dict.fromkeys(names)), list(dict.fromkeys(links))
    joined = f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1 else names[0]
    return (f"The pipeline waits for {joined}, which agentflow never starts. Start "
            f"{'them' if len(names) > 1 else 'it'} in GitLab, then approve this stop. "
            f"Pipeline{'s' if len(links) > 1 else ''}: {', '.join(links)}")


class CIGitLabLane:
    """`_merged_since_ready`, `_settled_on_gitlab`, `_note_manual`, `_seen_manual`, `_manual_wait`, `_note_allowed` and
    `_awaits_pipeline` for `ci_lane.CILane`; relies on its `cfg`, `run`, `worktree`, `_forge`, `_pushed_sha`,
    `_needs_evidence`, `_merge_state` and `_ci_stop`."""

    cfg: Config
    run: Run
    worktree: Path
    _manual_last: frozenset[tuple[int, str]] = frozenset()  # the manual jobs the poll just before waited for

    if TYPE_CHECKING:

        def _forge(self) -> forges.Forge: ...

        def _pushed_sha(self) -> str: ...

        def _needs_evidence(self, sha: str) -> bool: ...

        def _merge_state(self, url: str) -> forges.MergeState: ...

        def _ci_stop(self, key: str, summary: str) -> str: ...

    def _on_gitlab(self) -> bool:
        return self.cfg.hosts.forge in integrations.GITLAB_KINDS

    def _merged_since_ready(self, url: str) -> bool:
        """True when this run marked the merge request ready before and it is merged now, by an earlier pass or by a
        person. GitLab refuses to ready it again, and there is nothing to ready: `_auto_merge` judges it."""
        if not self._on_gitlab() or not any(e["type"] == "pr_marked_ready" for e in self.run.events.read()):
            return False
        try:
            return self._forge().pr_merge_state(self.worktree, url).state == "MERGED"
        except forges.HostError:
            return False

    def _settled_on_gitlab(self, key: str, url: str) -> forges.MergeState | None:
        """The merge state to decide on. While the merge request is open, `PENDING` and still at the pushed commit, it is
        read again every `ci.poll_s` seconds, for at most `ci.timeout_min` minutes; still pending then is the `ci_failed`
        stop and `None`. A pause or a cancel meanwhile is `None` too. Raises `HostError`."""
        poll, limit = float(self.cfg.ci["poll_s"]), float(self.cfg.ci["timeout_min"]) * 60
        started = time.monotonic()
        while True:
            state = self._merge_state(url)
            if state.state != "OPEN" or state.merge_state != "PENDING" or state.head != self._pushed_sha():
                return state
            if time.monotonic() - started >= limit:
                self._ci_stop(key, STILL_RUNNING.format(minutes=self.cfg.ci["timeout_min"], sha=self._pushed_sha()[:12],
                                                        host=host_name(self.cfg.hosts.forge)))
                return None
            time.sleep(poll)
            self.run.refresh()
            if halted(self.run.state["status"]):
                return None

    def _note_manual(self, key: str, checks: Sequence[forges.Check]) -> None:
        """Record the unstarted manual jobs the log doesn't hold yet (`ci_manual_seen`, one event per pipeline). A job
        is known by its pipeline and name."""
        if not self._on_gitlab() or not any(check.manual for check in checks):
            return
        known = {(job.pipeline, job.name) for job in self._seen_manual()}
        new: dict[int, list[dict]] = {}
        for check in checks:
            for job in check.manual:
                if (job.pipeline, job.name) not in known:
                    known.add((job.pipeline, job.name))
                    new.setdefault(job.pipeline, []).append(
                        {"id": job.job, "name": job.name, "required": job.required, "trigger": job.trigger})
        for pipeline, jobs in new.items():
            self.run.emit("ci_manual_seen", key=key, pipeline=pipeline, jobs=jobs)

    def _seen_manual(self) -> tuple[forges.ManualJob, ...]:
        """Every job of the run's `ci_manual_seen` events, which outlive the runner; a malformed row is skipped."""
        if not self._on_gitlab():
            return ()
        found = []
        for event in self.run.events.read():
            if event["type"] == "ci_manual_seen" and isinstance(event.get("jobs"), list):
                found += [_seen_job(event.get("pipeline"), row) for row in event["jobs"]]
        return tuple(job for job in found if job is not None)

    def _waited_for(self, checks: Sequence[forges.Check]) -> list[tuple[forges.ManualJob, str]]:
        """The manual jobs the run waits for a person to start (Design §4, cases 2 and 3), each with its check's link:
        none while a check failed or a pending one can still move."""
        from agentflow.ci_lane import PENDING, failed_checks  # in the function: `ci_lane` imports this module

        if not self._on_gitlab() or failed_checks(list(checks)):
            return []
        pending = [check for check in checks if check.bucket in PENDING]
        if not all(check.held for check in pending):
            return []
        if pending:
            return [(job, check.link) for check in checks for job in check.manual if job.required]
        named = set(self.cfg.verify.ci_checks)  # an optional job named as evidence would never report
        optional = [(job, check.link) for check in checks for job in check.manual if job.name in named]
        return optional if optional and self._needs_evidence(self._pushed_sha()) else []

    def _manual_wait(self, key: str, url: str, checks: Sequence[forges.Check]) -> Literal["no", "again", "stopped"]:
        """`no` when the run waits for no manual job, `again` on the first poll that shows one (two polls in a row must
        agree), `stopped` once the `ci_manual_job` stop is raised, after the watch's hold is ended. Call it on every
        poll: a `no` forgets the poll before."""
        waiting = self._waited_for(checks)
        found = frozenset((job.pipeline, job.name) for job, _ in waiting)
        before, self._manual_last = self._manual_last, found
        if not found:
            return "no"
        if found != before:
            return "again"
        self._manual_last = frozenset()
        if self.run.state.get("hold"):  # before the stop: `metrics` reads the hold's end as a wait's
            self.run.emit("run_hold_ended", key=key)
        raise_hitl(self.cfg, self.run, MANUAL_STOP, key, _manual_text(waiting), human_only=True)
        return "stopped"

    def _note_allowed(self, key: str, checks: Sequence[forges.Check]) -> None:
        """Record the jobs that failed where the pipeline allows it (`ci_allowed_failures`), when their names differ
        from the last event's. No event counts as an empty list."""
        if not self._on_gitlab():
            return
        names = sorted({check.name for check in checks if check.allowed})
        last = [e for e in self.run.events.read() if e["type"] == "ci_allowed_failures"]
        if names != (last[-1].get("jobs") if last else []):
            self.run.emit("ci_allowed_failures", key=key, sha=self._pushed_sha(), jobs=names)

    def _awaits_pipeline(self, checks: Sequence[forges.Check], waited_min: float) -> bool:
        """Passing checks that are commit statuses alone (none has a log) don't pass before `ci.appear_min`: a pipeline
        may still appear (D39)."""
        if not self._on_gitlab() or waited_min >= float(self.cfg.ci["appear_min"]):
            return False
        host = self._forge()
        return all(host.job_of(check) is None for check in checks)
