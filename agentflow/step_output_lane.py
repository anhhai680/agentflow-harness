"""A step's start baseline and finish bookkeeping, mixed into `lanes.Executor`.

`StepOutput` records and checks the baseline a step starts from, and records, commits or fails the step at its end.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Literal

from agentflow import backlog_file, backlog_writes, step_state, vuln
from agentflow.commit_checks import accepted, runner_commits, runner_head
from agentflow.conditions import fmt
from agentflow.flow_control import current_refine, refine_note_block, refine_subject
from agentflow.forbidden_revert import baseline_after_reverts
from agentflow.gitops import (CommitRejected, GitError, NothingToCommit, commit, commit_artifact, commits_between,
                              git_state_changes, head, head_tree, outside_only, reconcile_baseline, shown)
from agentflow.guards import Violation, changed_paths, path_matches, snapshot
from agentflow.hitl import raise_hitl

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agentflow.conditions import Ctx
    from agentflow.config import Config, Step
    from agentflow.hitl import StepResult
    from agentflow.state import Run
    from agentflow.step_state import StepRun

Outcome = Literal["done", "skipped", "stopped"]

READ_ONLY_REVERT = "Revert these before the run continues: a later step commits the whole work tree."


class StepOutput:
    """The start-baseline and finish methods of `lanes.Executor`."""

    cfg: Config
    run: Run
    ctx: Ctx
    worktree: Path
    # provided by `lanes.Executor` and its other mixins; annotations only, so they never shadow the real methods
    _fenced: Callable[[Step, str], bool]
    _forbid: Callable[[StepRun], list[str]]
    _values: Callable[[StepRun], dict[str, str]]

    def _finish(self, sr: StepRun, result: StepResult) -> Outcome:
        if self._fenced(sr.step, sr.key):  # checked again after the gates, before any snapshot or commit
            outside = self._outside_output(sr)
            if outside:
                return self._fail(sr, outside)
        if step_state.mtime(self.run.progress_path()) in (None, sr.progress_mtime):
            self.run.emit("progress_not_updated", key=sr.key)
        sha = None
        tree = snapshot(self.worktree) if sr.step.gates else None  # what the gates passed on, for later checks
        if sr.step.commit is True:
            subject = fmt(sr.step.message or f"Step {sr.key}", self._values(sr))
            refine = current_refine(self.run, sr.phase.name)
            parts = [subject, result.summary.strip()]
            if refine is not None:  # refined work goes on top as a new commit, with the note
                parts = [refine_subject(sr.step.id, subject), result.summary.strip(), refine_note_block(refine)]
            message = "\n\n".join(part for part in parts if part)
            try:
                if self._fenced(sr.step, sr.key):  # its artifact alone, and the commit checked to hold exactly that
                    sha = commit_artifact(self.worktree, message, self.cfg, fmt(str(sr.step.output), self.ctx),
                                          expected_head=runner_head(self.run))
                else:
                    sha = commit(self.worktree, message, self.cfg, expected_head=runner_head(self.run),
                                 forbid=self._forbid(sr))
            except CommitRejected as exc:
                return self._fail(sr, [Violation(exc.kind, str(exc), exc.paths)])
            except NothingToCommit:
                sha = None
            if sha:
                self.run.emit("step_committed", key=sr.key, sha=sha, summary=result.summary)
                failed = self._record_output(sr)
                if failed:
                    return self._fail(sr, failed)
            else:
                sha = self._accepted_head(sr.key)
        extra = {"tree": tree} if tree else {}
        self._remember_code_map(sr, result)
        self._remember_lessons_cited(sr, result)
        self.run.emit("step_finished", key=sr.key, status="done", summary=result.summary, sha=sha, **extra)
        return "done"

    def _accepted_unfinished(self, key: str) -> list[dict]:
        """The `commits_accepted` events, under any key, since `key` first started after it last finished as done (all
        of its starts when it never did). A failed or retried step restarts on a `HEAD` that already holds those
        commits, so they count for it until it is done."""
        events = self.run.events.read()
        first = None
        for index, event in enumerate(events):
            if event.get("key") != key:
                continue
            if event["type"] == "step_finished" and event.get("status") == "done":
                first = None
            elif event["type"] == "step_started" and first is None:
                first = index
        return [] if first is None else accepted(events[first:])

    def _accepted_head(self, key: str) -> str | None:
        """For a step with nothing left to commit: the `HEAD` a person's commits were last accepted at while it was
        unfinished, when `HEAD` is still that commit (their commit holds the step's work)."""
        events = self._accepted_unfinished(key)
        return events[-1]["sha"] if events and events[-1].get("sha") == head(self.worktree) else None

    def _record_output(self, sr: StepRun) -> list[Violation]:
        """After a step committed its `output`: put the path in the run's backlog item when it is the run's spec or
        plan (`backlog_writes.after_output`). The violations that fail the step when the runner's own commit is refused;
        none when the step wrote nothing to record."""
        if not sr.step.output:
            return []
        try:
            backlog_writes.after_output(self.cfg, self.run, self.worktree, self._values(sr),
                                        fmt(str(sr.step.output), self._values(sr)))
        except CommitRejected as exc:
            return [Violation(exc.kind, str(exc))]
        except backlog_file.EditRefused as exc:
            return [Violation("guard_violation", str(exc))]
        return []

    def _remember_code_map(self, sr: StepRun, result: StepResult) -> None:
        """Keep the code map a finished step reported, once per entry (any case). A stopped step never gets here."""
        known = {str(c.get("text")).casefold() for c in self.run.state.get("code_map") or []}
        for entry in result.code_map:
            if entry.casefold() not in known:
                known.add(entry.casefold())
                self.run.emit("code_noted", text=entry, key=sr.key)

    def _remember_lessons_cited(self, sr: StepRun, result: StepResult) -> None:
        """One `lesson_cited` per lesson a finished step cites that the step's latest `lessons_injected` carried;
        an id that was not injected is ignored. A stopped step never gets here."""
        if not result.lessons_cited:
            return
        injected = [e for e in self.run.events.read() if e["type"] == "lessons_injected" and e.get("key") == sr.key]
        carried = set(injected[-1].get("ids") or []) if injected else set()
        for lesson_id in dict.fromkeys(result.lessons_cited):
            if lesson_id in carried:
                self.run.emit("lesson_cited", key=sr.key, id=lesson_id)

    def _outside_output(self, sr: StepRun, missing_ok: bool = False) -> list[Violation]:
        """For a fenced step (`_fenced`): what in the tree is more than an edit of its `output`, against the step's
        baseline (`gitops.outside_only`). A step with no `output` has nothing it may edit, and one with no baseline has
        nothing to be checked against: both are violations too. With `missing_ok`, a step that is not a reconcile step
        (it writes its `output`, as a speculated phase's step does) may not have written it yet: before it starts, and
        after a call that stopped short of it. A reconcile step revises a file that is there, so it never may."""
        if not sr.step.output:
            return [Violation("outside_output", f"reconcile step {sr.step.id} has no output, so it may edit nothing")]
        if sr.reconcile_base is None:
            return [Violation("outside_output", f"reconcile step {sr.step.id} has no baseline to be checked against")]
        rel = fmt(str(sr.step.output), self.ctx)
        found = outside_only(self.worktree, rel, sr.reconcile_base)
        if missing_ok and not sr.step.reconciles and not os.path.lexists(self.worktree / rel):
            missing = f"{shown(rel)} was deleted or is not a regular file"
            found = [v for v in found if v.detail != missing]
        return found

    def _reconcile_start(self, sr: StepRun, fresh: bool) -> list[Violation]:
        """The baseline a reconcile step is checked against, then the check itself.

        The git state (`gitops.git_state`) is the one recorded at the step's first start in the run, kept across
        resumes, approvals and rounds: an approved stop never adopts a changed config, filter, attribute file or
        replace ref. Only a human's `agentflow retry` of the step (`step_retry`) takes a new one. The flagged index
        entries and the ignored paths are this attempt's: a resumed step keeps them, so a runner that died mid-turn
        never adopts what that turn changed, and a fresh start or a human's approval reads them again (the human looked
        at the tree). A git state that differs from the kept one is refused before those lists are read, since reading
        them runs `git status`."""
        original: dict | None = None
        recorded: dict | None = None
        for event in self.run.events.read():
            if event.get("key") != sr.key:
                continue
            if event["type"] == "step_retry":
                original = recorded = None
            elif event["type"] == "hitl_approved":
                recorded = None
            elif event["type"] == "reconcile_baseline" and isinstance(event.get("baseline"), dict):
                original = original or event["baseline"].get("git_state")
                recorded = event["baseline"]
        branch = self.run.state.get("branch")
        if recorded is not None and not fresh:
            sr.reconcile_base = {**recorded, "git_state": original or recorded.get("git_state")}
            return self._outside_output(sr, missing_ok=True)
        if original is not None:
            changed = git_state_changes(self.worktree, {"branch": branch, "git_state": original})
            if changed:
                return changed
        try:
            base = reconcile_baseline(self.worktree, branch)
        except (GitError, OSError, ValueError) as exc:
            return [Violation("outside_output", f"cannot read the work tree's state, so it cannot be trusted: {exc}")]
        if original is not None:
            base["git_state"] = original
        sr.reconcile_base = base
        self.run.emit("reconcile_baseline", key=sr.key, baseline=base)
        return self._outside_output(sr, missing_ok=True)

    def _fail(self, sr: StepRun, violations: list[Violation]) -> Outcome:
        """A guard tripped: the step fails with no retry, and a human looks at the tree."""
        summary = f"Guard violation in {sr.key}: {step_state.violation_text(violations)}"
        if sr.step.reconciles and any(v.kind == "outside_output" for v in violations):
            summary += (". Remove or revert the file(s) named here before you approve or reject: a later step commits "
                        "the whole work tree.")
        if any(v.kind == "read_only_edit" for v in violations):
            summary += f". {READ_ONLY_REVERT}"
        self.run.emit("guard_tripped", key=sr.key, violations=[
            {"kind": v.kind, "detail": v.detail, **({"paths": list(v.paths)} if v.paths else {})} for v in violations])
        raise_hitl(self.cfg, self.run, "guard_violation", sr.key, summary)
        self.run.emit("step_finished", key=sr.key, status="failed", summary=summary)
        return "stopped"

    def _uncommitted_forbidden(self, tree: str) -> list[str]:
        """Forbidden paths that differ between `HEAD` and `tree` (changes nobody has committed): `guardrails.forbidden_paths`
        and the lane's (`vuln.forbidden`), so a restart or a rebase never adopts an ignore file a vuln run left behind."""
        base = head(self.worktree) + "^{tree}"
        lane = str(self.run.state.get("pipeline") or "")
        patterns = [*self.cfg.guardrails.forbidden_paths, *vuln.forbidden(self.cfg, lane)]
        return [p for p in changed_paths(self.worktree, base, tree) if any(path_matches(p, g) for g in patterns)]

    def _baseline(self, key: str, since: list[dict], started: dict) -> tuple[str, str] | list[Violation]:
        """`(start_head, start_tree)` the guards compare a resumed step against, or the violations that
        make the step fail before any call.

        The recorded start, unless the runner committed other work since (another task while this one
        was parked, a recorded decision, a person's constraint override) or a person's commits were accepted (under any
        key: a resolver's acceptance serves its parent step too): then `HEAD` and the tree as they are now
        (`step_rebased`), so those commits never count as the agent moving `HEAD`. After an acceptance the tree is
        `HEAD`'s own, so uncommitted edits stay in the guards' view. A rebase is refused when a commit since the start
        is neither recorded nor accepted (an agent committed), or when the tree holds an uncommitted change to a
        forbidden path: adopting either would hide it from the guards.

        A path the runner put back since the start (`forbidden_reverted`) is moved in the start tree alone, to what it
        was put back to: otherwise the restore would read as the step's own change of that path.
        """
        head_sha = started.get("start_head") or head(self.worktree)
        tree = started.get("start_tree") or snapshot(self.worktree)
        rebased = 0
        for event in since:
            if event["type"] == "step_rebased" and event.get("key") == key:
                head_sha, tree, rebased = event["start_head"], event["start_tree"], event["seq"]
        tree = baseline_after_reverts(self.worktree, tree, since, key, rebased)
        others = [e for e in since if e.get("sha") and e["seq"] > rebased
                  and ((e["type"] == "step_committed" and e.get("key") != key)
                       or e["type"] in ("constraint_approved", "commits_accepted"))]
        if not others:
            return head_sha, tree
        ours = runner_commits(self.run)
        by_person = accepted(others)
        try:
            moved = commits_between(self.worktree, head_sha,
                                    exclude=[e["target"] for e in by_person if e.get("target")])
        except GitError as exc:
            return [Violation("agent_commit", f"cannot tell what moved HEAD since {head_sha[:12]}: {exc}")]
        foreign = [sha for sha in moved if sha not in ours]
        if foreign:
            shown = ", ".join(sha[:12] for sha in foreign)
            return [Violation("agent_commit", f"HEAD moved by commit(s) the runner did not make: {shown}")]
        now_tree = snapshot(self.worktree)
        dirty = self._uncommitted_forbidden(now_tree)
        if dirty:
            return [Violation("forbidden_path", path) for path in dirty]
        now_head = head(self.worktree)
        if by_person:
            now_tree = head_tree(self.worktree)
        self.run.emit("step_rebased", key=key, start_head=now_head, start_tree=now_tree,
                      reason=f"the runner committed or accepted {len(others)} other change(s) since the step started")
        return now_head, now_tree

    def _since_step_started(self, key: str) -> list[dict]:
        """Events from the step's last `step_started` on (empty when it never started)."""
        events = self.run.events.read()
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "step_started" and events[index].get("key") == key:
                return events[index:]
        return []
