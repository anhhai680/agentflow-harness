"""Bringing the target branch into the run's branch before its pull request is opened (`finish`).

A pull request goes to `project.fork_from`, the branch the run was cut from. A run can last hours, so by the
time `finish` runs that branch may hold newer commits, and some may conflict. `run_sync` makes the branch hold
the latest `origin/<fork_from>` first, and never lets the merge break the system:

1. `git pull --no-commit` starts the merge and leaves it uncommitted in the work tree: up to date (nothing to do),
   clean, or conflicted.
2. Conflicts are the `sync` session's to resolve, a security-overlay path included (issue #198): the run records each
   one an agent resolved (`security_path_resolved_by_agent`, `base_synced.security_paths`, the merge message), and
   the conformance audit's `security_path_reviewed` obligation wants a review after it. A conflict is a human's when
   a path is a `human_paths` match or a forbidden path (the stop is raised `human_only`: the generic `resolve` session
   never takes it), or has no conflict markers to work with: a binary file, a deleted side. The session edits files
   only; it never commits. A text conflict whose markers are already gone, because a person or an earlier session
   settled it and stopped before `git add`, is staged by the runner (`merge_stages.had_text_conflict`).
3. Nothing is committed until the merged tree has passed the `sync` session's gates (and the eval gate when
   the pack defines `eval_required` and it holds). A clean merge is checked too: a textually clean merge can
   still break behaviour. A failing gate goes back to the `sync` session as a fix attempt; none left, or no
   session, and a human gets it.
4. The runner commits the merge (`gitops.commit_sync`) and records `base_synced`, so `foreign_commits` knows
   the merge is its own and the target's commits are not. A forbidden path the merge decided (content equal to
   neither side) stops the run, with one exception: in a `backlog` pack, the backlog file the runner settled itself
   right after the pull (`backlog_writes.bring_in`: the target's file with the run's own recorded changes made on it
   again), recorded as `backlog_blob` on `sync_started`, and only while that exact blob is what is staged. A resumed
   merge takes the blob back from the `sync_started` of the same target; with none, the file is refused as before.

A stop leaves the merge in progress in the work tree and pushes nothing, so a human can finish it and resume.
A resumed merge keeps the target it started on; to take a newer one, a person runs `git merge --abort` in the run's
work tree and resumes.
This module only brings the target branch into the run's branch: nothing is pushed to the target, and a human
merges the pull request.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from agentflow import backlog_writes, forge, late_change, vuln
from agentflow.agents import make_agents
from agentflow.backlog_file import EditRefused
from agentflow.ci_evidence import left_to_ci
from agentflow.config import Config, ConfigError, Phase, Step, backlog_path, worktrees_root
from agentflow.config_trust import take_gates
from agentflow.conformance import probe_before_push
from agentflow.forge import HostError
from agentflow.gate_report import failed_paths
from agentflow.gates import GateResult, gates_ok, record_results, run_gates, run_gates_reusing
from agentflow.gitops import (
    CommitRejected,
    GitError,
    PullResult,
    PushRejected,
    _git_or_raise,
    add_detached_worktree,
    changed_between,
    commit_sync,
    conflict_markers,
    head,
    merge_base,
    merge_in_progress,
    merge_target,
    pull_base,
    push,
    remove_worktree,
    unmerged_paths,
)
from agentflow.guards import HARDENED, path_matches, snapshot
from agentflow.hitl import ResultError, raise_hitl, read_result
from agentflow.late_review import session_since_commit
from agentflow.merge_stages import had_text_conflict
from agentflow.sync_baseline import both_sides, split

if TYPE_CHECKING:
    from agentflow.conditions import Ctx
    from agentflow.state import Run

Outcome = Literal["done", "skipped", "stopped"]
DEFAULT_ROUNDS = 2
MERGEABLE_TRIES = 4


class SyncLane:
    """`run_sync` and `confirm_mergeable` for `lanes.Executor`; relies on its `cfg`, `run`, `ctx`, `worktree`,
    `run_agent_step`, `decide`, `_gate_report`, `runner_commits_only`, and `late_review` and `_late_open`."""

    cfg: Config
    run: Run
    ctx: Ctx
    worktree: Path
    # provided by the other mixins of `lanes.Executor`; annotations only, so they never shadow the real methods
    run_agent_step: Callable[..., Outcome]
    decide: Callable[[Phase, Any, str], tuple[bool | None, str]]
    runner_commits_only: Callable[[str], bool]
    _gate_report: Callable[[list[GateResult]], str]
    late_review: Callable[[Phase, Step | None, str], Outcome]
    _late_open: Callable[[str], bool]

    # ------------------------------------------------------------------ the sync

    def _moved_step(self, phase: Phase, step: Step) -> Step | None:
        """`step` with the `gates` and `sync` the config holds for it since the merge, keeping its `sync.gate_tier`
        (`sync_and_push` passes a copy, which `take_gates` does not reach). None when the config has no such step, or
        it lost its `sync`."""
        under = list(self.cfg.phases[phase.name].steps)
        for found in under:  # a `finish` may sit inside a group
            under.extend(found.steps)
        now = next((s for s in under if (s.id, s.type, s.lanes) == (step.id, step.type, step.lanes)), None)
        if now is None or (step.sync is not None and now.sync is None):
            return None
        sync = step.sync if step.sync is None else replace(now.sync, gate_tier=step.sync.gate_tier)
        return replace(step, gates=now.gates, sync=sync)

    def _take_merged_gates(self, phase: Phase, step: Step, key: str) -> Step | None:
        """Move the run to the gates of the commit just merged (`config_trust.take_gates`), and give the step to check
        the merge with. None once a stop is raised: a merge is never committed unchecked."""
        target = self.cfg.project.fork_from
        abort = ("Nothing was committed or pushed. The merge is left in progress in the run's work tree: once the cause "
                 "is fixed, run `git merge --abort` there and resume, so the sync starts again.")
        try:
            if not take_gates(self.run, self.cfg):
                return step
        except ConfigError as exc:
            why = f"{exc.path}: {exc.message}" if exc.path else exc.message
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not take the gates of origin/{target}: {why[:2000]}",
                       extra=abort)
            return None
        self.agents.clear()  # the loop holds this dict too
        self.agents.update(make_agents(self.cfg))
        moved = self._moved_step(phase, step)
        if moved is None:
            raise_hitl(self.cfg, self.run, "blocked", key,
                       f"The config taken with origin/{target} has no `sync` for step {step.id}, so the merge cannot be "
                       "checked.", extra=abort)
        return moved

    def run_sync(self, phase: Phase, step: Step, key: str) -> Outcome:
        """Bring `origin/<fork_from>` into the branch: "done" (up to date, or merged and committed) or "stopped"."""
        target = self.cfg.project.fork_from
        wt = self.worktree
        backlog = backlog_path(self.cfg.work_source)
        blob = ""  # the backlog file the runner settled and staged itself for this merge
        try:
            if merge_in_progress(wt):  # a stop, or a human, left a merge half done: pick it up where it is
                pulled = PullResult("conflicted" if unmerged_paths(wt) else "merged", merge_target(wt), unmerged_paths(wt))
                blob = self._settled_backlog(pulled.target_sha)
            else:
                pulled = pull_base(wt, target)
                if pulled.status != "up_to_date":
                    blob = backlog_writes.bring_in(self.cfg, self.run, wt, pulled.target_sha, pulled.conflicts)
        except GitError as exc:
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not bring origin/{target} into the branch: {exc}")
            return "stopped"
        except (EditRefused, OSError, ValueError) as exc:  # the replay of the run's own backlog changes
            raise_hitl(self.cfg, self.run, "blocked", key,
                       f"Could not bring {backlog} in from origin/{target} with this run's changes: {exc}",
                       extra=f"The merge is left in progress in the run's work tree; nothing was committed or pushed. "
                             f"If the item is committed only on your local {target}, push it first, then run "
                             "`git merge --abort` in the run's work tree and resume, so the sync starts again.")
            return "stopped"
        if pulled.status == "up_to_date":
            return "done"
        if blob:  # settled by the runner: never a conflict a session is told about, nor code a person resolved
            pulled = replace(pulled, conflicts=[p for p in pulled.conflicts if p != backlog])
        extra = {"backlog_blob": blob} if blob else {}
        self.run.emit("sync_started", key=key, target=target, target_sha=pulled.target_sha, conflicts=pulled.conflicts,
                      **extra)
        checked = self._take_merged_gates(phase, step, key)  # the tree now holds the target: check it with its gates
        if checked is None:
            return "stopped"
        step = checked
        notes: list[str] = []  # what the resolver said, for the pull request
        # security-overlay paths a session resolved: each is recorded as it happens (so a stop and resume keeps it) and
        # audited by conformance; this list starts from what an earlier pass of the same merge recorded
        security: list[str] = self._recorded_security(pulled.target_sha)
        if pulled.conflicts and self._resolve_conflicts(phase, step, key, notes, security, pulled.target_sha) == "stopped":
            return "stopped"
        if security:
            notes.append(f"Security paths resolved by the sync session: {', '.join(security)}")
        gated = self._verify_merge(phase, step, key, notes)
        if gated != "done":
            return gated
        message = f"Merge origin/{target} into {self.run.state.get('branch') or 'the branch'}"
        if notes:
            message += "\n\n" + "\n".join(notes)
        session = session_since_commit(self.run.events.read(), key)  # asked before the merge is a recorded commit
        try:
            sha = commit_sync(wt, message, self.cfg, pulled.target_sha, forbid=vuln.run_forbidden(self.cfg, self.run),
                              runner_blob=(backlog, blob) if backlog and blob else None)
        except CommitRejected as exc:
            raise_hitl(self.cfg, self.run, "guard_violation", key, f"Guard violation in {key}: {exc.kind}: {exc}")
            return "stopped"
        except GitError as exc:
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not commit the merge of origin/{target}: {exc}")
            return "stopped"
        self.run.emit("base_synced", key=key, sha=sha, target=pulled.target_sha, branch=target,
                      conflicts=pulled.conflicts, notes=notes, gates=self._merge_gates_line(key), security_paths=security,
                      agent_edited=session and self._edited(wt, sha, pulled.conflicts, [backlog] if blob else []))
        return "done"

    @staticmethod
    def _edited(worktree: Path, sha: str, conflicts: list[str], skip: list[str]) -> bool:
        """Whether the merge `sha` differs from git's own; true when that cannot be read."""
        change = late_change.read(worktree, sha, merge=True, conflicts=conflicts, skip=skip)
        return change.paths is None or bool(change.fallback) or bool(change.paths)

    def _settled_backlog(self, target_sha: str) -> str:
        """The backlog blob the runner staged for the merge of `target_sha`, read back from the latest `sync_started`
        of that target ("" when there is none: a merge from before the runner settled the file, or a person's)."""
        latest: dict = {}
        for e in self.run.events.read():
            if e["type"] == "sync_started" and e.get("target_sha") == target_sha:
                latest = e
        return str(latest.get("backlog_blob") or "")

    def _recorded_security(self, target_sha: str) -> list[str]:
        """The security paths already recorded for the merge of `target_sha` (an earlier pass that stopped)."""
        paths: list[str] = []
        for e in self.run.events.read():
            if e["type"] == "security_path_resolved_by_agent" and e.get("target_sha") == target_sha:
                paths.extend(p for p in e.get("paths") or [] if p not in paths)
        return paths

    def _record_security(self, key: str, target_sha: str, found: list[str], security: list[str]) -> None:
        """Add the security paths in `found` to `security` and emit the event for the new ones at once."""
        new = [p for p in found if self._security_path(p) and p not in security]
        if new:
            security.extend(new)
            self.run.emit("security_path_resolved_by_agent", key=key, paths=new, target_sha=target_sha)

    # ------------------------------------------------------------------ conflicts

    def _resolve_conflicts(self, phase: Phase, step: Step, key: str, notes: list[str], security: list[str],
                           target_sha: str) -> Outcome:
        """Resolve the unmerged paths, round by round. `security` collects the security-overlay paths the sync session
        was handed (or whose markers were already gone and the runner staged): none is a human's stop, so the run keeps
        a record of each (`run_sync`)."""
        sync = step.sync
        rounds = int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))
        left_over = ""  # what the last round left unresolved, told to the next session
        for _ in range(max(1, rounds)):
            unmerged = unmerged_paths(self.worktree)
            if not unmerged:
                return "done"
            marked = conflict_markers(self.worktree, unmerged)
            # a text conflict whose markers are gone was settled by a person or a session that stopped before `git add`
            settled = [p for p in unmerged if p not in marked and not self._human_only(p, sync)
                       and had_text_conflict(self.worktree, p)]
            if settled:
                self._record_security(key, target_sha, settled, security)
                _git_or_raise(self.worktree, "add", "--", *settled)
                unmerged = unmerged_paths(self.worktree)
                if not unmerged:
                    return "done"
                marked = conflict_markers(self.worktree, unmerged)
            manual = [p for p in unmerged if p not in marked or self._human_only(p, sync)]
            if manual or sync is None:
                shown = manual or unmerged
                why = ("the conflict is not one the runner resolves on its own (a `human_paths` match, a forbidden "
                       "path, a file without conflict markers, or no `sync` session is configured)")
                raise_hitl(self.cfg, self.run, "blocked", key,
                           f"origin/{self.cfg.project.fork_from} conflicts with the branch in: {', '.join(shown)}.",
                           extra=f"{why}.\n\nIn the run's work tree, resolve the conflicts, `git add` each resolved "
                                 "file, and resume. Nothing was committed or pushed.",
                           human_only=any(self._human_only(p, sync) for p in shown))  # a rule's, never the resolver's
                return "stopped"
            report = self._sync_report(marked, left_over)
            session = self._next_sync_session(key, sync)
            outcome = self.run_agent_step(self._plain(phase), sync, f"{key}/{sync.id}-{session}",
                                          extra={"sync_report": report}, role=sync.role)
            if outcome != "done":
                return "stopped"
            self._note(f"{key}/{sync.id}-{session}", notes)
            still = conflict_markers(self.worktree, marked)
            self._record_security(key, target_sha, [p for p in marked if p not in still], security)
            if not still:
                _git_or_raise(self.worktree, "add", "--", *marked)  # what a person does once a file is resolved
                return "done"
            left_over = f"Conflict markers are still in: {', '.join(still)}."
        raise_hitl(self.cfg, self.run, "blocked", key,
                   f"The conflicts with origin/{self.cfg.project.fork_from} were not resolved after {rounds} session(s).",
                   extra=f"Still unresolved: {', '.join(unmerged_paths(self.worktree))}. Nothing was committed or pushed.")
        return "stopped"

    def _human_only(self, path: str, sync: Step | None) -> bool:
        """A path a rule reserves for a person: a `sync.human_paths` match or a forbidden path."""
        patterns = [*(sync.human_paths if sync else []), *self.cfg.guardrails.forbidden_paths]
        return any(path_matches(path, pattern) for pattern in patterns)

    def _security_path(self, path: str) -> bool:
        """A path of the security overlay: the sync session resolves it, and the run records that it did."""
        return any(path_matches(path, pattern) for pattern in self.cfg.overlays.get("security", {}).get("when_paths", []))

    def _sync_report(self, paths: list[str], left_over: str) -> str:
        target = self.cfg.project.fork_from
        listing = "\n".join(f"- `{p}`" for p in paths)
        more = f"\n\n{left_over}" if left_over else ""
        return (f"Branch: `{self.run.state.get('branch')}`. Target: `origin/{target}` "
                f"(`{merge_target(self.worktree)[:12]}`).\n\nFiles with conflict markers:\n\n{listing}{more}")

    # ------------------------------------------------------------------ the merged tree must pass

    def _verify_merge(self, phase: Phase, step: Step, key: str, notes: list[str]) -> Outcome:
        """Run the gates on the merged, uncommitted tree; a failure is the `sync` session's to fix, else a human's."""
        sync = step.sync
        if sync is None or not sync.gates:
            return "done"
        if step.gates:  # the environment, before a gate needs it
            setup = run_gates(self.cfg, step.gates, self.worktree, self.run.gate_log_dir(key))
            if not gates_ok(setup):
                names = ", ".join(r.name for r in setup if not (r.passed or r.skipped))
                raise_hitl(self.cfg, self.run, "blocked", key, f"The environment for checking the merge did not come up: {names}.")
                return "stopped"
        names = sync.gates if isinstance(sync.gates, list) else [sync.gates]
        eval_needed = False  # a pack that defines no `eval_required` has no eval gate to run
        if "eval_required" in self.cfg.conditions:
            eval_needed, _ = self.decide(phase, "eval_required", f"{key}.eval_required")
            if eval_needed is None:
                return "stopped"
        results = self._run_merge_gates(key, names, with_eval=bool(eval_needed), tier=sync.gate_tier)
        if gates_ok(results):
            return "done"
        failed = [r for r in results if not (r.passed or r.skipped)]
        target = self.cfg.project.fork_from
        target_red = self._target_red(key, failed)
        own = [r for r in failed if r.name not in target_red]
        if failed and not own:  # every failure is the target's own: the branch has nothing to fix
            raise_hitl(self.cfg, self.run, "gate_failed", key,
                       f"origin/{target} (`{merge_target(self.worktree)[:12]}`) already fails the same tests: "
                       f"{', '.join(target_red)}. The target itself is red; the merge did not cause it.",
                       extra="Nothing was committed or pushed.\n\n" + self._gate_report(failed))
            return "stopped"
        if not sync.fix_loop:
            raise_hitl(self.cfg, self.run, "gate_failed", key,
                       f"The merge of origin/{target} fails: {', '.join(r.name for r in own)}. "
                       "Nothing was committed or pushed.", extra=self._gate_report(own))
            return "stopped"
        failed = own
        report = self._sync_report([], "")
        if target_red:
            report += f"\n\nThese gates also fail on origin/{target} itself, so leave them: {', '.join(target_red)}."
        session = self._next_sync_session(key, sync)
        outcome = self.run_agent_step(self._plain(phase), sync, f"{key}/{sync.id}-{session}",
                                      extra={"sync_report": report}, role=sync.role,
                                      fix_first=failed)
        if outcome != "done":
            return "stopped"
        self._note(f"{key}/{sync.id}-{session}", notes)
        if eval_needed:  # the session ran its own gates; the eval gate is the runner's, and a fix never skips it
            again = self._run_merge_gates(key, [], with_eval=True)
            if not gates_ok(again):
                bad = [r for r in again if not (r.passed or r.skipped)]
                raise_hitl(self.cfg, self.run, "gate_failed", key,
                           f"The merge of origin/{self.cfg.project.fork_from} fails the eval gate. "
                           "Nothing was committed or pushed.", extra=self._gate_report(bad))
                return "stopped"
        return "done"

    def _run_merge_gates(self, key: str, names: list[str], with_eval: bool, tier: str = "full") -> list[GateResult]:
        """The `sync` gates on the merged, uncommitted tree, at `tier` (the `sync` step's `gate_tier`): an affected
        run takes the paths both sides changed since the merge base, plus the conflicted ones (`sync_baseline.both_sides`);
        what only the target changed was checked there already. With no merge base it runs in full. The eval gate
        runs in full."""
        results: list[GateResult] = []
        tree = snapshot(self.worktree)
        if names:
            changed = self._both_sides() if tier == "affected" else []
            if changed is None:
                tier, changed = "full", []
            results += run_gates_reusing(self.cfg, self.run, key, names if len(names) > 1 else names[0],
                                         self.worktree, self.run.gate_log_dir(key), tree,
                                         tier="affected" if tier == "affected" else "full", changed=changed)
        if with_eval:
            results += run_gates_reusing(self.cfg, self.run, key, ["eval"], self.worktree, self.run.gate_log_dir(key),
                                         tree)
        record_results(self.run, key, results, tree)
        return results

    def _both_sides(self) -> list[str] | None:
        """The paths the branch and the target both changed since their merge base, plus the conflicted ones; None when
        there is no merge or no merge base (the caller runs the full tier then, never a wider affected set)."""
        wt = self.worktree
        target = merge_target(wt)
        if not target:
            return None
        base = merge_base(wt, "HEAD", target)
        if not base:
            return None
        try:
            return both_sides(changed_between(wt, base, "HEAD"), changed_between(wt, base, target),
                              unmerged_paths(wt))
        except (GitError, subprocess.CalledProcessError, OSError):
            return None

    def _target_red(self, key: str, failed: list[GateResult]) -> list[str]:
        """The names of the failed gates whose failing files fail on the target alone too. The failed files run in a
        throwaway work tree of the target's commit (never the run's own), through the normal gate runner; a gate
        with no `affected` command or no named file is never judged here, so it stays the branch's."""
        sha = merge_target(self.worktree)
        runs = [(r, g) for r in failed if not r.skipped and not r.timed_out and sha
                and (g := self.cfg.gates.get(r.name)) is not None and g.affected is not None]
        if not runs:
            return []
        on_merge = {r.name: files for r, g in runs
                    if (files := failed_paths(r.report, r.raw_tail, self._tree_paths(snapshot(self.worktree)),
                                              g.affected.paths if g.affected else []))}
        if not on_merge:
            return []
        path = worktrees_root(self.cfg, self.run.repo) / f"{self.run.id}-baseline"
        on_target: dict[str, list[str]] = {}
        tracked = self._tree_paths(sha)
        try:
            remove_worktree(self.worktree, path)
            add_detached_worktree(self.worktree, path, sha)
            logs = self.run.gate_log_dir(key) / "baseline"
            logs.mkdir(parents=True, exist_ok=True)
            for name, files in on_merge.items():
                gate = self.cfg.gates[name]
                for res in run_gates(self.cfg, [name], path, logs, tier="affected", changed=files):
                    if res.name == name and not (res.passed or res.skipped):  # not a gate it needs
                        on_target[name] = failed_paths(res.report, res.raw_tail, tracked,
                                                       gate.affected.paths if gate.affected else [])
        except (GitError, subprocess.CalledProcessError, OSError):
            return []  # no baseline: the failure is the branch's, as before
        finally:
            remove_worktree(self.worktree, path)
        return split(on_merge, on_target, list(on_merge))[0]

    def _tree_paths(self, treeish: str) -> set[str]:
        proc = subprocess.run(["git", *HARDENED, "ls-tree", "-r", "-z", "--name-only", treeish], cwd=self.worktree,
                              capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", check=False)
        return {p for p in proc.stdout.split("\0") if p} if proc.returncode == 0 else set()

    def _merge_gates_line(self, key: str) -> str:
        last: dict[str, dict] = {}
        for e in self.run.events.read():
            if e["type"] == "gate_result" and str(e.get("key")).startswith(key):  # the sessions' own runs count too
                last[str(e.get("gate"))] = e
        return ", ".join(f"{gate} {'– skipped' if e.get('skipped') else '✓' if e.get('passed') else '✗'}"
                         for gate, e in last.items())

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _plain(phase: Phase) -> Phase:
        return Phase(name=phase.name, agent=phase.agent, model=None, skip_if=None, steps=[])

    def _next_sync_session(self, key: str, sync: Step) -> int:
        """The next `sync` session's number; a session a stop interrupted is resumed rather than counted past."""
        prefix = f"{key}/{sync.id}-"
        rows = {k: r for k, r in self.run.state["steps"].items() if k.startswith(prefix)}
        unfinished = [k for k, r in rows.items() if r.get("status") not in ("done", "unchanged")]
        return int(unfinished[0].rsplit("-", 1)[1]) if unfinished else len(rows) + 1

    def _note(self, step_key: str, notes: list[str]) -> None:
        try:
            summary = read_result(self.run.result_path(step_key)).summary.strip()
        except (ResultError, OSError):
            return
        if summary:
            notes.append(summary)

    # ------------------------------------------------------------------ after the pull request exists

    def confirm_mergeable(self, phase: Phase, step: Step, key: str, url: str) -> Outcome:
        """GitHub's verdict on the new pull request. Main may have moved since the fetch: on `CONFLICTING`, bring the
        target in again and push, up to `ci.sync_rounds` times, then a human. "UNKNOWN" and a failed read are not a
        verdict: the `ci` step is the backstop. Such a merge is pushed with no audit after it, so the `sync` step's
        gates check it at the full tier, whatever its `gate_tier` (except where CI stands in for the verify set: see
        `sync_and_push`), and in a vuln run the probe checks it before the
        push (`conformance.probe_before_push`): a resolution that took the target's vulnerable lockfile stops there."""
        rounds = int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))
        for attempt in range(rounds + 1):
            if self._mergeable(url) != "CONFLICTING":
                return "done"
            if attempt == rounds:
                break
            if self.sync_and_push(phase, step, key)[0] != "done":
                return "stopped"
        raise_hitl(self.cfg, self.run, "blocked", key,
                   f"{url} still conflicts with origin/{self.cfg.project.fork_from} after {rounds} sync(s).")
        return "stopped"

    def sync_and_push(self, phase: Phase, step: Step | None, key: str, *,
                      moved_ok: bool = False) -> tuple[str, str]:
        """One round of bringing the target in and pushing the result, with the `sync` gates at the full tier, the
        late review of what an agent changed, and the vuln probe before the push. A review pass an earlier stop left
        open goes on first: it may hold edits that would stop the pull. With no `step` (a pipeline with no `sync:`,
        for a commit a stop left unpushed) nothing is merged. Returns `("done", pushed sha)`, or `("stopped", "")`
        once a stop is raised.
        With `moved_ok`, a push git refused because the remote branch moved returns `("moved", "")` with no stop and
        no event; any other push failure is still a stop."""
        # Under `verify.evidence: ci` the run's own audit left the verify set to CI, and the `ci` step holds the pull
        # request back until the pushed commit has its evidence, so the sync keeps its own tier. A log with no such
        # audit (an `evidence: local` run, a fallback, a `pr_sync` record) is not covered: it stays at the full tier.
        full = step
        sync = step.sync if step is not None else None
        if sync is not None and not (self.cfg.verify.evidence == "ci" and left_to_ci(self.run.events.read())):
            full = replace(step, sync=replace(sync, gate_tier="full"))
        branch = str(self.run.state.get("branch") or "")
        if self._late_open(key) and self.late_review(phase, step, key) != "done":
            return "stopped", ""
        if full is not None and self.run_sync(phase, full, key) != "done":
            return "stopped", ""
        if self.late_review(phase, step, key) != "done" or not self.runner_commits_only(key):
            return "stopped", ""
        try:
            sha = head(self.worktree)
        except (GitError, subprocess.CalledProcessError) as exc:
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not read HEAD of {self.worktree}: {exc}")
            return "stopped", ""
        if not probe_before_push(self.cfg, self.run, self.worktree, key):
            return "stopped", ""
        try:
            push(self.worktree, branch, sha=sha)
        except GitError as exc:
            if moved_ok and isinstance(exc, PushRejected):
                return "moved", ""
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not push {branch} after syncing it: {exc}")
            return "stopped", ""
        self.run.emit("sync_pushed", key=key, sha=sha)  # the merge commit alone proves no push (`pushes`)
        return "done", sha

    def _mergeable(self, url: str) -> str:
        pause = min(float(self.cfg.ci.get("poll_s", 0) or 0), 3.0)
        verdict = "UNKNOWN"
        for _ in range(MERGEABLE_TRIES):
            try:
                verdict = forge.for_repo(self.run.repo, self.cfg).pr_mergeable(self.worktree, url)
            except HostError:
                return "UNKNOWN"
            if verdict != "UNKNOWN":
                return verdict
            time.sleep(pause)
        return verdict

