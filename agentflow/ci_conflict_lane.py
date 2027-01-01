"""The `ci` step's conflicts: what each poll learns about one, and the syncs that bring the target in.

`_conflict` asks git and the host whether the pull request conflicts with its target now; `ci_conflict.py` decides
whether the runner syncs it or leaves it. A sync is the pipeline's own `finish` sync, pushed (`ci_synced`, with the
reason `conflicts` or `base_moved`, each counted apart up to `ci.sync_rounds`).

`_before_ready` asks once more right before the pull request is marked ready. A conflict left then flags it: in the
`pr_marked_ready` event, in the step's summary (`_ready_summary`) and in one notification (`_tell_conflict`).
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentflow import vuln
from agentflow.ci_conflict import Answer, Conflict, Left, flagged, leave_reason, ready_summary
from agentflow.config import PR_SYNC_PIPELINE, Config, Phase, Step, backlog_path
from agentflow.flow_control import halted
from agentflow.forge import Forge, HostError, MergeState
from agentflow.gitops import head, is_ancestor, merge_in_progress
from agentflow.guards import path_matches
from agentflow.hitl import notify_run
from agentflow.merge_preview import Preview, both_changed, contained, preview
from agentflow.repo_context import HOST_LABELS
from agentflow.sync_lane import DEFAULT_ROUNDS

if TYPE_CHECKING:
    from agentflow.state import Run


class CIConflictLane:
    """The conflict side of `ci_lane.CILane`; relies on its `cfg`, `run`, `worktree`, `_forge`, `_pushed_sha`,
    `_merge_state`, `_syncs_since_approval`, `_sync_for` and `_ci_raise`, and on `SyncLane._human_only`."""

    cfg: Config
    run: Run
    worktree: Path
    # provided by the other mixins of `lanes.Executor`; annotations only, so they never shadow the real methods
    _forge: Callable[[], Forge]
    _pushed_sha: Callable[[], str]
    _merge_state: Callable[..., MergeState]
    _syncs_since_approval: Callable[..., int]
    _sync_for: Callable[..., Literal["wait", "moved", "stopped"]]
    _ci_raise: Callable[..., None]
    _human_only: Callable[[str, Step | None], bool]

    _previewed: tuple[tuple[str, str], Preview] | None = None  # the commits merged last, and what git said
    _listed: tuple[tuple[str, str], list[str] | None] | None = None  # and the files both of them changed

    def _conflict(self, key: str, url: str, *, last: bool = False) -> Answer:
        """Whether the pull request conflicts now, and what the runner does about it. Writes no event and never
        raises. With `last`, the question asked before the pull request is ready, an `UNKNOWN` host verdict is read
        again when git can't say: no later poll would find the conflict."""
        if not self._syncs_conflicts():
            return Answer("none")
        pushed = self._pushed_sha()
        if not pushed:
            return Answer("none")
        tip, held = contained(self.worktree, self.cfg.project.fork_from, pushed)
        if held is None:
            return Answer("unfetched")
        if held:  # nothing to merge, whatever the host still says
            return Answer("none")
        try:
            state = self._forge().pr_merge_state(self.worktree, url)
            if last and state.mergeable == "UNKNOWN" and self._preview(pushed, tip).state == "unknown":
                state = self._merge_state(url)
        except HostError:
            state = None  # git decides alone
        host_says = state is not None and state.mergeable == "CONFLICTING"
        if state is not None:
            if state.state != "OPEN":
                return Answer("none")
            if state.head != pushed:  # a head the runner did not push is never synced over
                return Answer("other_head", Left("head_moved") if host_says else None)
        seen = self._preview(pushed, tip)
        if seen.state != "conflict" and not host_says:
            return Answer("none")
        files: tuple[str, ...] | None = seen.files
        if seen.state != "clean" and not files:  # git names none: the files both sides changed stand in
            both = self._both_changed(pushed, tip)
            files = None if both is None else tuple(both)
        phase = self.cfg.phases.get(key.split("/")[0])
        step = None if phase is None else ci_finish_step(self.cfg, phase)
        sync = None if step is None else step.sync
        backlog = backlog_path(self.cfg.work_source)  # the runner settles that file itself
        forbidden = vuln.run_forbidden(self.cfg, self.run)
        reserved = any(self._human_only(path, sync) or any(path_matches(path, pattern) for pattern in forbidden)
                       for path in files or () if path != backlog)
        try:
            can_push = is_ancestor(self.worktree, pushed, head(self.worktree)) is True
            resuming = merge_in_progress(self.worktree)
        except (OSError, subprocess.CalledProcessError):  # git can't say: nothing is pushed over
            can_push = resuming = False
        conflict = Conflict(files, reserved, any(path != backlog for path in seen.unmarked), resuming)
        reason = leave_reason(conflict, has_sync=step is not None, can_push=can_push,
                              used=self._syncs_since_approval(key, "ci_synced", "conflicts"),
                              limit=int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS)))
        return Answer("sync") if reason is None else Answer("leave", Left(reason, seen.files))

    def _before_ready(self, phase: Phase, key: str,
                      url: str) -> tuple[Literal["ready", "wait", "stopped"], Left | None]:
        """The last question, since the CI evidence and the dependency review can take long after the last poll:
        "ready" with the conflict the runner leaves (None without one), "wait" after a sync (watch again), or
        "stopped".

        A failed fetch is asked again every `ci.poll_s` for `ci.appear_min` minutes in all; a pause or a cancel ends
        that wait. Then only the host can say whether there is a conflict. No sync starts for a halted run."""
        started = time.monotonic()
        while True:
            answer = self._conflict(key, url, last=True)
            if answer.state == "sync":
                self.run.refresh()  # the evidence and the review since the last poll looked at neither
                if halted(self.run.state["status"]):
                    return "stopped", None
                return self._conflict_sync(phase, key, url), None
            if answer.state != "unfetched":
                return "ready", answer.left
            if time.monotonic() - started >= float(self.cfg.ci["appear_min"]) * 60:
                return "ready", self._unfetched_left(url)
            time.sleep(float(self.cfg.ci["poll_s"]))
            self.run.refresh()
            if halted(self.run.state["status"]):
                return "stopped", None

    def _unfetched_left(self, url: str) -> Left | None:
        """The conflict the host reports for a pull request whose target can't be fetched; None when it reports none or
        can't be read."""
        try:
            state = self._merge_state(url)
        except HostError:
            return None
        if state.state != "OPEN" or state.mergeable != "CONFLICTING":
            return None
        return Left("unfetched" if state.head == self._pushed_sha() else "head_moved")

    def _tell_conflict(self, url: str, left: Left) -> None:
        """The notification for a pull request marked ready with a conflict. It names no file: a file name is text from
        the repository."""
        notify_run(self.cfg, self.run, ready_summary(url, self.cfg.project.fork_from, left.reason))

    def _ready_summary(self, url: str) -> str:
        """The step's summary for the ready pull request, one marked ready with a conflict included."""
        return ready_summary(url, self.cfg.project.fork_from, flagged(self.run.events.read()))

    def _preview(self, ours: str, theirs: str) -> Preview:
        """`merge_preview.preview`, asked once for the same two commits."""
        if self._previewed is None or self._previewed[0] != (ours, theirs):
            self._previewed = (ours, theirs), preview(self.worktree, ours, theirs)
        return self._previewed[1]

    def _both_changed(self, ours: str, theirs: str) -> list[str] | None:
        """`merge_preview.both_changed`, asked once for the same two commits."""
        if self._listed is None or self._listed[0] != (ours, theirs):
            self._listed = (ours, theirs), both_changed(self.worktree, ours, theirs)
        return self._listed[1]

    def _syncs_conflicts(self) -> bool:
        """Whether the watch syncs a conflicting pull request itself: a run's `ci` step does; a `pr_sync` record
        keeps its own sync loop and counts (`pr_sync_run`), so its watch stops as before."""
        return self.run.state.get("pipeline") != PR_SYNC_PIPELINE

    def _conflict_sync(self, phase: Phase, key: str, url: str) -> Literal["wait", "stopped"]:
        """A host runs no pull-request CI on a pull request that conflicts with its target: bring the target in through
        the pipeline's `finish` sync and push it (`ci_synced`), then watch again ("wait"). At most `ci.sync_rounds`
        such syncs since a human last approved a stop on this step, then a `blocked` stop ("stopped")."""
        used = self._syncs_since_approval(key, "ci_synced", "conflicts")
        if used >= int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS)):
            host = HOST_LABELS.get(self.cfg.hosts.forge, self.cfg.hosts.forge)
            self._ci_raise("blocked", key, f"{url} still conflicts with origin/{self.cfg.project.fork_from} after "
                                           f"{used} sync(s), and {host} runs no CI on a conflicting pull request.")
            return "stopped"
        status = self._sync_for("ci_synced", phase, key, "conflicts", used, url=url)
        return "wait" if status == "wait" else "stopped"

    def _moved_target_sync(self, phase: Phase, key: str, url: str) -> Literal["wait", "stopped", "none"]:
        """Issue #197: checks came back red while `origin/<target>` is not in the pushed head, so the failure may be the
        target's own or already fixed there. Merge the target in and push it (`ci_synced`, `base_moved`) before a fix
        session or a rerun is spent on the branch: "wait" (watch the new head), "stopped", or "none" when the target is
        in the head, no sync applies (a `pr_sync` record, no pushed sha, no `sync:` on `finish`) or `ci.sync_rounds`
        such syncs are used up, so the ordinary fix path goes on."""
        sha = self._pushed_sha()
        if not sha or ci_finish_step(self.cfg, phase) is None or not self._syncs_conflicts():
            return "none"
        used = self._syncs_since_approval(key, "ci_synced", "base_moved")
        if used >= int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS)):
            return "none"
        if contained(self.worktree, self.cfg.project.fork_from, sha)[1] is True:  # no answer is not "contained"
            return "none"
        status = self._sync_for("ci_synced", phase, key, "base_moved", used, url=url)
        return "wait" if status == "wait" else "stopped"


def ci_finish_step(cfg: Config, phase: Phase) -> Step | None:
    """The phase's first `type: finish` step that has a `sync:` sub-step (inside groups too): the one whose session
    the pre-merge sync runs. None when the phase has none."""
    del cfg  # the phase carries its own steps

    def walk(steps: list[Step]) -> Step | None:
        for step in steps:
            if step.type == "finish" and step.sync is not None:
                return step
            found = walk(step.steps)
            if found is not None:
                return found
        return None

    return walk(phase.steps)
