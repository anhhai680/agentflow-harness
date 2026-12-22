"""The feature lane: plan tasks, per-task review and commits, parking, decisions, and `finish`.

`FeatureLane` is mixed into `lanes.Executor` next to `flow_control.StepControl`.

`run_foreach` (a `foreach: plan_task` step) walks the plan's tasks in order. Before the first task, `size_plan`
(`sizing_lane`) sizes the open tasks that have not started, and their reviews, and `reroute` (`route_lane`) raises the
run's route profile when the plan or a task the sizer flagged `risk` calls for a larger one. A ticked task the run
never touched is passed over, and so is a task this run already committed. Each other task runs:

1. the implementer, `<step>/task-<n>/implement`, in a fresh session (a small plan: the previous
   task's session, with the `small_plan` skill; with the step's `carry`: the previous task's session while
   `carry.decide` allows it), with the gates and the fix loop of `run_agent_step`;
2. the reviewer, `<step>/task-<n>/review`, in a fresh session on the `review.role` model, given the
   diff range `<task start sha>..worktree`; blocking findings go back to the implementer's session
   once (with the pack's review-feedback skill, the gates again), then one re-review in a fresh session that gets
   those findings as text; still blocking: a `review_unresolved` stop (an unreadable review result is
   a `blocked` stop, never a clean review). Approving it gives a fresh reviewer one last look, with
   the human's note, and the task is committed, with any finding still open listed in its commit body.
   Every review round is a new session, so no reviewer inherits an earlier verdict; only a stop inside
   a round resumes that round's own session;
3. the implementer's gates again when the tree is not the one they last passed on (a `gate_failed`
   stop on `<task>/commit` if they fail), then `tick_task` and one commit `Task N: <title>` holding
   the work and the ticked boxes.

In a refine round (a rejected `build`), every task the run committed runs again in plan order: its
implementer resumes its own session with the note, its reviewer runs again on the review prompt in a
fresh session over the refine diff (from the task's previous commit),
with blocking findings, the fix round and `review_unresolved` as above counted within the round, and
the task is committed on top as `Refine Task N: <title>` with the note in the body. A reviewer cannot
answer `unchanged`. A task parked in the round holds back only the tasks that wait on it.
A rejected stop inside one task (`refine.scope`, `<step>/task-<n>`) refines only that task: the other
committed tasks are passed over as if committed in the round, unless a step of theirs still waits on an
earlier round's refine. A stop inside a task that was ever in a batch of several (any `plan_batched`, also before
a split) refines the whole phase. An implementer that answers `unchanged`, leaves the tree as its round started,
and started from the task's committed work gets no review (`review_skipped`) and no gate run: the task is recorded
as committed in the round with no commit (`sha: null`).

A small plan has no per-task review. Under a route profile with `per_task_review: false` (`route.mode: on`), a task
the plan sizer did not flag `risk`, outside the security overlay, gets none either: `review_skipped` records it once
(`route profile <P>`), and the task is committed as a small plan's is. A task with no plan-sizer answers keeps it.

Parking. A stop on a task's own step (`<task>/implement`, `/review` or `/commit`) is settled inside the walk
(`_settle_task_stop`): the resolver tries it first (`Resolver.take_over`), and one it cannot clear parks
(`_park`) when `hitl.parks_first` holds and some other task can still run. A guard stop parks only when it names
forbidden paths alone and `HEAD` is still the runner's. A member of a batch of several is split out of it
(`_split_out`, a `plan_batched` with `split`) and parks alone, unless it is the batch's last, whose review is the only
one of the members committed before it: that one stops. A member held behind a parked task is split out too, so it
later runs alone with a review of its own, and the batch's review covers only the members that ran. The park
shelves the task's uncommitted work in a ref (`gitops.shelve`), records `step_parked` with the stop's blast radius
(`park.blast_radius`), then puts the shelved paths back to `HEAD`. A task waits on a held one when it depends on it
or names one of its files (`park.waits_on`); the rest are built. The run stops for the first parked stop, promoted
to the run's wait, only when no runnable task remains, and nothing runs while that wait is pending. The others stay
answerable (`state["parked"]`): one settled while the run goes on lets its task (and the tasks waiting on it) run in
another walk of the plan, once its shelf is applied back (`_unshelve`; a shelf that no longer applies is a `blocked`
stop on `<task>/unshelve`, and approving it takes the tree as the person left it). A wait the walk handled is never
taken over again by `pipeline.walk` (`handled`). Each state change is an event, so a resumed run picks every task up
where it stopped, and first finishes a park a dead runner left half done (`_finish_shelving`). The events are
`step_parked` (with `stop_class`, `blast_radius`, `shelf`, `shelved` and `demoted`), `unit_unparked` (the shelf applied
back, with `conflict` when it did not apply and `head`, the `HEAD` it was applied on: the task's review range starts
there, and a review session that stopped before it starts fresh), `hitl_notified` (a person was told of the stop:
folded into `waiting.notified`, so a walk again, a resume or a restarted runner never sends the same stop's notice
twice, with parking on or off), `forbidden_reverted` (a guard park's forbidden edit set aside) and `plan_batched` with `split`.
A person's `approve --constraint` is `constraint_approved` (`constraint.py`) and the `constraint` field of
`hitl_approved`.

Waves. With `parallel.max_subagents` above 1 and the build phase on `claude` (`WaveLane.waves_on`: never in a refine
round or a small plan's session), the walk asks `wave_lane.WaveLane.wave_at` before it builds a task. When the task has
a `**Parallel group:**` and other open tasks of that group pass `waves.form_wave`'s checks, they are built together in
one session that fans them out to sub-agents (`<step>/wave-<n>/implement`), the build gates run once on the combined
tree, and each kept member is then reviewed and committed alone, in plan order, through `_run_task`. A member set aside
by the wave's attribution, and a task the checks turn away (`parallel_demoted`), is built alone as above. A grouped task
joins no batch. `_held_paths` holds the other uncommitted members' files, so a member's commit, park and shelf take
only its own.

`record_decisions` runs before an answered step resumes: an answer to a `spec_gap` question (or one
given with `--record`) runs `record_step` and commits its `message` (default `Decide <question> in the
<module> spec`) with only the files that step changed. `ambiguity`/`review_dispute`/`boundary` answers go in the task's
commit body. The pull request lists every answer the runner took itself (`by: runner`) under "Decisions the runner took".

`run_finish` first brings the latest `origin/<fork_from>` into the branch (`sync_lane`), then refuses
uncommitted changes, pushes the branch (never forced) and opens a draft pull request against `fork_from` whose
body, `runs/<run>/pr.md`, comes from `render_pr_body`, and checks GitHub finds it conflict-free.

With `ci.early_pr_after: <phase>`, `open_early_pr` pushes the branch and opens that draft pull request as soon as the
phase is approved, so CI runs while review does. It is a draft only: `finish` still audits the final tree, then
pushes it and updates the pull request's body (`pr_updated`) instead of opening one, and only the `ci` step marks it
ready. An early pull request that cannot be opened is `early_pr_failed`, never a stop: `finish` opens it as usual.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
import shlex
import subprocess
from collections import Counter
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentflow import (backlog_file, backlog_writes, carry, constraint, cross_review, finding_issues, forge, overlays,
                       park, pin_lane, precedent, route, sizing, sources, tracker, verification, vuln, waves)
from agentflow.autonomy import (
    AUTO_BY, FORBIDDEN, GUARD_KIND, PRECEDENT_BY, Resolver, as_finding, blocking_of, finding_line, queues)
from agentflow.commit_checks import foreign_commits, runner_head
from agentflow.conditions import Ctx, fmt, forbidden_plan_files, skill_text
from agentflow.config import Config, Phase, Step, brief_files, carry_limits, for_lane
from agentflow.conformance import audit, ci_stands_in, clean_tree, render_section
from agentflow.doubt import RECONCILE
from agentflow.flow_control import current_refine, halted, refine_note_block, refine_subject
from agentflow.forge import HostError
from agentflow.gates import deferred_full, failure_report, gates_ok, record_results, run_gates_reusing
from agentflow.gitops import (
    CommitRejected,
    GitError,
    NothingToCommit,
    changed_since,
    commit,
    dirty_paths,
    drop_shelf,
    head,
    head_tree,
    push,
    restore_paths,
    shelf_ref,
    shelve,
    unshelve,
)
from agentflow.guards import changed_paths, snapshot
from agentflow.hitl import (
    ResultError,
    clean_fact,
    notice_text,
    notify_run,
    park_wait,
    parks_first,
    raise_hitl,
    read_result,
)
from agentflow.issue_status import link

if TYPE_CHECKING:
    from agentflow.state import Run
    from agentflow.tracker import Tracker

Outcome = Literal["done", "skipped", "stopped"]
Settled = Literal["done", "parked", "stopped"]
PR_FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
TASK_N = re.compile(r"/task-(\d+)/")
UNSHELVE = "unshelve"  # `<task>/unshelve`: the stop for a shelf that no longer applies on top of `HEAD`
SHOWN_PATHS = 10
DONE_STATUSES = ("done", "unchanged")
# What settles a stop of a task (a person's answer, approval or retry, its shelf applied back): a wave member's fix is
# checked against the tree from then on (`FeatureLane._fix_base`), never against changes made before it.
FIX_SETTLED = ("hitl_approved", "hitl_answered", "step_retry", "unit_unparked")
SUMMARY_MAX = 60
FINAL_FIX = "final_fix"  # `finish`'s session that fixes what the full verify run on the final tree found
FINAL_FIX_MESSAGE = "Fix what the full verify run found"
EARLY_PR = "early_pr"  # the key suffix of the draft pull request opened before `finish`: `<phase>/early_pr`
EARLY_LINE = ("Early draft: review is still running. The runner audits conformance and updates this description "
              "before it marks the pull request ready.")
DEFAULT_RECORD = {"spec_gap": "record_step", "ambiguity": "commit_body", "review_dispute": "commit_body",
                  "boundary": "commit_body"}


def question_summary(text: str, limit: int = SUMMARY_MAX) -> str:
    """A question as a short commit-subject phrase: one line, no closing punctuation, cut at a word."""
    line = " ".join(str(text).split()).rstrip("?.!:; ")
    if len(line) > limit:
        line = line[:limit].rsplit(" ", 1)[0].rstrip(",;: ")
    return line


def wait_id(wait: dict) -> tuple[str, str]:
    """What tells one wait from another: its key and when it was raised."""
    return str(wait.get("key")), str(wait.get("since"))


def under(key: str, tkey: str) -> bool:
    """Whether `key` is task `tkey` or one of its steps."""
    return key == tkey or key.startswith(tkey + "/")


def earlier_review(findings: list[dict], note: str | None) -> str:
    """All a fresh re-review knows of the last one: its blocking findings and a human's note, as text."""
    parts = []
    if findings:
        lines = "\n".join(finding_line(f) for f in findings)
        parts.append(f"An earlier review found these blocking problems:\n\n{lines}\n\n"
                     "Check each one against the code as it is now, and review the whole range as well.")
    if note:
        parts.append(f"A human looked at the last review and said: {note}")
    return "\n\n".join(parts)


class FeatureLane:
    """`run_foreach`, `record_decisions`, `handled`, `run_finish` and `final_check` for `lanes.Executor`; relies on
    its `cfg`, `run`, `ctx`, `worktree`, `run_agent_step`, `size_plan`, `decide`, `_waiting_on`, `_since_step_started`
    and `_gate_report`, on `run_sync`, `confirm_mergeable`, `_plain` and `_sync_report` from `sync_lane.SyncLane`, and
    on `file_findings` from `finding_issue_lane.FindingIssueLane`. `Executor.__init__` sets `handled_waits`."""

    cfg: Config
    run: Run
    ctx: Ctx
    worktree: Path
    handled_waits: set[tuple[str, str]]  # `wait_id`s of the waits the plan walk settled itself

    # ------------------------------------------------------------------ plan tasks

    _task_total: int | None = None  # how many `### Task N` the plan holds, ticked or not: set by `run_foreach`
    _batch_of: dict[int, list[int]] | None = None  # task number -> its batch (`step.batch`): set by `run_foreach`

    def _task_payload(self, key: str) -> dict | None:
        """`{"n", "of"}` for a plan task's step, so the dashboard's total is the plan's, not the tasks seen so far."""
        match = TASK_N.search(key)
        if match is None or not self._task_total:
            return None
        return {"n": int(match[1]), "of": self._task_total}

    def handled(self, wait: dict | None) -> bool:
        """Whether the plan walk already handled this wait (resolved, parked or told a person of it), so
        `pipeline.walk` must not take it over again."""
        return wait is not None and wait_id(wait) in self.handled_waits

    def run_foreach(self, phase: Phase, step: Step, prefix: str) -> Outcome:
        """Every plan task in order, as described in the module docstring. "stopped" = a human is needed."""
        rel = self.ctx.values.get("plan") or ""
        plan = self.worktree / rel if rel else None
        if plan is None or not plan.is_file():
            if self._waiting_on(prefix):
                return "stopped"
            module = self.ctx.values.get("module") or "?"
            raise_hitl(self.cfg, self.run, "blocked", prefix,
                       f"{prefix} runs once per plan task, but there is no plan for `{module}` yet.")
            return "stopped"
        self._finish_shelving(prefix)
        self.run.refresh()
        waiting = self.run.state["waiting"]
        if waiting is not None and waiting.get("promoted"):  # the person's: nothing runs, and nothing is raised
            self.handled_waits.add(wait_id(waiting))
            return "stopped"
        if self._needs_human_files(plan, prefix):
            return "stopped"
        self._task_total = len(sources.parse_plan(plan))
        self._scale_budget(plan)
        small = self._small_plan(phase, step, prefix)
        if small is None:
            return "stopped"
        self._batch_of = self._batches(phase, step, plan, prefix, small)
        self._note_candidates(plan, prefix)
        if self.size_plan(phase, step, plan, prefix, small) == "stopped":
            return "stopped"
        if self.route_record() is not None:  # the plan sizer's answers can raise the route before the first task
            self.reroute(tasks=self.plan_open_tasks(), risk=self._plan_flags_risk(plan, prefix))
        while True:
            stopped, held, attempted = self._plan_pass(phase, step, plan, rel, prefix, small)
            if stopped:
                return "stopped"
            if not held:
                return "done"
            if self._stop_for_parked(prefix):
                return "stopped"
            # Held tasks but nothing parked: a parked stop was settled during this pass, so its
            # task (and the tasks waiting on it) can run now. Walk the plan again.
            if not attempted:
                raise_hitl(self.cfg, self.run, "blocked", prefix,
                           f"Tasks {sorted(held)} of {prefix} are held back, but no parked stop explains it.")
                return "stopped"

    def _note_candidates(self, plan: Path, prefix: str) -> None:
        """With waves on, once per run: record the pairs of open ungrouped tasks that could share a parallel group.
        A resume or a refine pass finds the event already there and records nothing."""
        if self.cfg.parallel.max_subagents <= 1:
            return
        if any(e["type"] == "parallel_candidates" for e in self.run.events.read()):
            return
        pairs = waves.candidates(sources.parse_plan(plan), self.cfg.parallel.serial_paths)
        self.run.emit("parallel_candidates", key=prefix, pairs=[list(pair) for pair in pairs])

    def _scale_budget(self, plan: Path) -> None:
        """Once per run, raise the soft budget to fit the plan: `task_budget_usd` per unticked task on top of
        the spend so far, plus a quarter of `run_budget_usd` for verify, review and ship. It never lowers the
        budget, never raises the hard one (an estimate above it notifies once, and the run goes on), and a
        budget a human set stays as they set it. A run started before the soft budget (no `soft_budget_usd`)
        raises its one budget, as it always did."""
        per_task = float(self.cfg.defaults.task_budget_usd)
        if per_task <= 0:
            return
        events = self.run.events.read()
        if any(e["type"] == "budget_scaled" for e in events):
            return
        if any(e["type"] == "run_updated" and e.get("budget_usd") is not None and e.get("by") != "runner"
               for e in events):
            return
        unticked = sum(1 for task in sources.parse_plan(plan) if task.open)
        state = self.run.state
        spend = float(state.get("spend_usd") or 0.0)
        target = round(spend + per_task * unticked + 0.25 * self.cfg.defaults.run_budget_usd, 2)
        soft = state.get("soft_budget_usd")
        if soft is None:
            current = float(state.get("budget_usd") or self.cfg.defaults.run_budget_usd)
            raised = target > current
            if raised:
                self.run.emit("run_updated", budget_usd=target)
            self.run.emit("budget_scaled", budget_usd=max(target, current), previous=current, tasks=unticked,
                          per_task=per_task, raised=raised)
            return
        current = float(soft)
        raised = target > current
        if raised:
            self.run.emit("run_updated", soft_budget_usd=target)
        self.run.emit("budget_scaled", budget_usd=max(target, current), previous=current, tasks=unticked,
                      per_task=per_task, raised=raised, soft=True)
        hard = state.get("budget_usd")
        if hard and target > float(hard):
            self.run.emit("budget_estimate_over_hard", estimate=target, hard=float(hard))
            notify_run(self.cfg, self.run, f"the plan's estimate ${target:.2f} is above the hard budget "
                                           f"${float(hard):.2f}; the run goes on and stops there for approval")

    def _needs_human_files(self, plan: Path, prefix: str) -> bool:
        """Stop before the first task when an open task names a forbidden path: the guards would fail that task
        after every task before it was built. An approval of this stop (the human made the change, or edited the
        plan) lets the run go on; the check is not repeated. True = stopped."""
        if self._waiting_on(prefix):
            return True
        if any(e["type"] == "hitl_approved" and e.get("key") == prefix and e.get("kind") != "guard_violation"
               for e in self.run.events.read()):  # approving a plan sizer's edit stop says nothing about the plan
            return False
        tasks = sources.parse_plan(plan)
        todo = [t for t in tasks if not self._committed(f"{prefix}/task-{t.n}")]
        found = forbidden_plan_files(self.cfg, todo)
        if not found:
            return False
        lines = "; ".join(f"Task {n}: {', '.join(paths)}" for n, paths in found.items())
        raise_hitl(self.cfg, self.run, "blocked", prefix,
                   f"The plan needs files that `guardrails.forbidden_paths` refuses in a run, so no agent can write "
                   f"them ({lines}). Make those changes yourself in the run's worktree and commit them, or edit the "
                   f"plan to drop them, then approve.")
        return True

    def _plan_pass(self, phase: Phase, step: Step, plan: Path, rel: str, prefix: str,
                   small: dict) -> tuple[bool, set[int], bool]:
        """One walk over the plan: `(stopped, held task numbers, whether any task was attempted)`. It first writes the
        override commits a person approved (`constraint.write`), while a parked task's work is still on its shelf."""
        if not constraint.write(self.cfg, self.run, self.worktree):
            self.run.refresh()
            if self.run.state["waiting"] is not None:  # the person's: neither the resolver nor a park takes it
                self.handled_waits.add(wait_id(self.run.state["waiting"]))
            return True, set(), False
        held: set[int] = set()
        previous: str | None = None
        previous_n: int | None = None
        carry_prev: str | None = None  # the task this walk ran and committed last, which the next one may carry
        attempted = False
        refine = self._refine_round(phase)
        tasks = sources.parse_plan(plan)
        texts = {t.n: t for t in tasks}
        for task in tasks:
            self.run.refresh()
            tkey = f"{prefix}/task-{task.n}"
            impl_key = f"{tkey}/implement"
            if not task.open and impl_key not in self.run.state["steps"]:
                continue
            if self._committed(tkey):
                if refine and not self._committed(tkey, refine) and self._sent_back(tkey):
                    if self._parked(tkey) or park.waits_on(task, held, texts):
                        held.add(task.n)
                        continue
                    attempted = True
                    if not self._unshelve(tkey):
                        return True, held, attempted
                    settled = self._task_outcome(tkey, partial(self._refine_task, phase, step, plan, rel, task, tkey,
                                                               small, refine))
                    if settled == "stopped":
                        return True, held, attempted
                    if settled == "parked":
                        held.add(task.n)  # parked in the refine round: independent tasks are refined on
                        continue
                previous, previous_n = impl_key, task.n
                carry_prev = None  # committed by an earlier walk: never a carry source
                continue
            if self.waves_on(phase, step, small):
                waved = self.wave_at(phase, step, plan, rel, prefix, task, tasks, held, small)
                if waved == "stopped":
                    return True, held, True
                if waved == "ran":
                    attempted = True
                    self.run.refresh()
                    carry_prev = None  # a wave's session is never a carry source
                    if self._committed(tkey):
                        previous, previous_n = impl_key, task.n
                        continue
                    if self._parked(tkey):
                        held.add(task.n)
                        continue
                    # set aside by the wave's attribution: built alone below
            batch = (self._batch_of or {}).get(task.n) if not refine else None
            if self._parked(tkey) or park.waits_on(task, held, texts):
                held.add(task.n)
                carry_prev = None
                if batch and task.n != batch[-1]:  # the batch's one review would cover a member that never ran
                    self._split_out(prefix, task.n)
                continue
            in_batch = self._continues_batch(batch, task.n, previous_n, tasks)
            share = previous if small.get("shared_session") or in_batch else None
            carried = False
            if share is None and not batch and not small.get("active") and not refine:
                share = self._carry(step, tkey, carry_prev)
                carried = share is not None
            attempted = True
            if not self._unshelve(tkey):
                return True, held, attempted
            members = [texts[n] for n in batch] if batch else None
            settled = self._task_outcome(tkey, partial(self._run_task, phase, step, plan, rel, task, tkey, small, share,
                                                       batch=members, prefix=prefix, carried=carried))
            if settled == "stopped":
                return True, held, attempted
            if settled == "parked":
                held.add(task.n)
                carry_prev = None
                continue
            previous, previous_n = impl_key, task.n
            carry_prev = None if batch or small.get("active") or refine else tkey
        return False, held, attempted

    @staticmethod
    def _continues_batch(batch: list[int] | None, n: int, previous_n: int | None,
                         tasks: list[sources.PlanTask]) -> bool:
        """Whether task `n` continues the session of `previous_n`: the member before it in its batch, and the plan's
        task right before it. A member split out between them ran in that session, and its work is shelved."""
        if not batch or previous_n is None or n not in batch or batch.index(n) == 0:
            return False
        order = [t.n for t in tasks]
        before = order[order.index(n) - 1] if order.index(n) > 0 else None
        return previous_n == batch[batch.index(n) - 1] == before

    def _batches(self, phase: Phase, step: Step, plan: Path, prefix: str, small: dict) -> dict[int, list[int]]:
        """Task number -> its batch (`step.batch`), decided once per run and kept in a `plan_batched` event, so a
        resume sees the same batches after their tasks were ticked. None in a small plan or a refine round. The last
        `plan_batched` counts, so a member split out of its batch (`_split_out`) stays out; a batch of one is none.
        With waves on (`parallel.max_subagents` above 1), a task with a `**Parallel group:**` joins no batch."""
        if not step.batch or small.get("active") or self._refine_round(phase):
            return {}
        recorded = [e for e in self.run.events.read() if e["type"] == "plan_batched" and e.get("key") == prefix]
        if recorded:
            batches = [list(b) for b in recorded[-1].get("batches") or []]
        else:
            tasks = sources.parse_plan(plan)
            grouped = {t.n for t in tasks if t.group is not None} if self.cfg.parallel.max_subagents > 1 else set()
            batches = sources.plan_batches(tasks, int(step.batch.get("max_tasks", 3)),
                                           int(step.batch.get("max_files", 3)), skip=grouped)
            self.run.emit("plan_batched", key=prefix, batches=batches)
        return {n: batch for batch in batches if len(batch) > 1 for n in batch}

    def _split_out(self, prefix: str, n: int) -> None:
        """Take task `n` out of its batch, so it parks and later runs alone with a review of its own: every batch
        is kept, and `n`'s becomes the batch without `n`, then `[n]`, recorded as the last `plan_batched` so a
        resume and the review see the split (`hitl.rejected_scope` reads every `plan_batched`, so a rejected stop
        of `n` still refines the whole phase)."""
        recorded = [e for e in self.run.events.read() if e["type"] == "plan_batched" and e.get("key") == prefix]
        batches: list[list[int]] = []
        for batch in (recorded[-1].get("batches") or []) if recorded else []:
            members = [int(m) for m in batch]
            batches.extend([[m for m in members if m != n], [n]] if n in members else [members])
        self.run.emit("plan_batched", key=prefix, batches=batches, split=n)
        self._batch_of = {m: batch for batch in batches if len(batch) > 1 for m in batch}

    def _carry(self, step: Step, tkey: str, carry_prev: str | None) -> str | None:
        """The implement key whose session task `tkey`'s implementer resumes under the step's `carry`, or None for a
        fresh one. Decided once per task and recorded (`session_carried` / `carry_declined`), so a restarted runner takes
        the same answer; nothing is recorded with `carry` off, or with no task in this walk to carry (`carry_prev`)."""
        key = f"{tkey}/implement"
        max_tasks, max_context_pct = carry_limits(step)
        steps = self.run.state["steps"]
        if max_tasks <= 1 or (steps.get(key) or {}).get("session_id"):  # off, or the step has its own session
            return None
        events = self.run.events.read()
        known = carry.recorded(events, key)
        if known is not None:
            return known[0]
        if carry_prev is None:
            return None
        share, reason = carry.decide(events, steps, carry_prev, key, max_tasks, max_context_pct)
        if share is None:
            self.run.emit("carry_declined", key=key, reason=reason, **{"from": f"{carry_prev}/implement"})
            return None
        session = str(steps[share]["session_id"])
        self.run.emit("session_carried", key=key, session_id=session, tasks=carry.tasks_in(events, session) + 1,
                      **{"from": share})
        return share

    def _small_plan(self, phase: Phase, step: Step, prefix: str) -> dict | None:
        """`small_plan` with `active: True` when its `when` holds, `{}` when it does not, None = stopped to ask."""
        small = step.small_plan
        if not small:
            return {}
        when = small.get("when")
        if when is not None:
            value, _reason = self.decide(phase, when, f"{prefix}.small_plan")
            if value is None:
                return None
            if not value:
                return {}
        return {**small, "active": True}

    def _refine_round(self, phase: Phase) -> int:
        refine = self.run.state.get("refine") or {}
        return int(refine.get("round") or 0) if refine.get("phase") == phase.name else 0

    def _round_events(self, phase: Phase) -> list[dict]:
        """The run's events, or in a refine round only those since the phase was rejected: review rounds,
        the fix round and approvals of unresolved findings count afresh in each refine round."""
        events = self.run.events.read()
        if not self._refine_round(phase):
            return events
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "phase_rejected" and events[index].get("phase") == phase.name:
                return events[index + 1 :]
        return events

    def _sent_back(self, tkey: str) -> bool:
        """Whether this refine round refines committed task `tkey`: every task in a phase-level round. A round
        scoped to one task (a rejected stop inside it) passes over the others as if already committed in the
        round, unless a step of theirs still waits on an earlier round's refine (`refine_pending`)."""
        scope = (self.run.state.get("refine") or {}).get("scope")
        if not scope or tkey == scope:
            return True
        steps = self.run.state["steps"]  # the task's own steps only: a resolver's row (`…/resolve-N`) is never settled
        return any((steps.get(f"{tkey}/{part}") or {}).get("status") == "refine_pending"
                   for part in ("implement", "review", "commit"))

    def _changed_nothing(self, tkey: str) -> bool:
        """The implementer answered `unchanged`, the tree is the one its last `step_started` recorded, and that
        tree held nothing uncommitted of this task's (an earlier round's edits left by a stop are still to review)."""
        impl_key = f"{tkey}/implement"
        if (self.run.state["steps"].get(impl_key) or {}).get("status") != "unchanged":
            return False
        started = [e for e in self.run.events.read() if e["type"] == "step_started" and e.get("key") == impl_key]
        if not started:
            return False
        start_tree, start_head = str(started[-1].get("start_tree") or ""), str(started[-1].get("start_head") or "")
        if not start_tree or not start_head or start_tree != snapshot(self.worktree):
            return False
        held = self._held_paths(tkey)  # other parked tasks' files are theirs, not this task's
        return not [p for p in changed_paths(self.worktree, f"{start_head}^{{tree}}", start_tree) if p not in held]

    def _committed(self, tkey: str, round_: int = 0) -> bool:
        return any(e["type"] == "task_committed" and e.get("key") == tkey and int(e.get("round") or 0) == round_
                   for e in self.run.events.read())

    def _parked(self, tkey: str) -> bool:
        """Whether a stop of task `tkey` (any of its steps) is parked."""
        return any(under(key, tkey) for key in self.run.state.get("parked") or {})

    def _stop_for_parked(self, prefix: str) -> bool:
        """No runnable task remains: the first parked question becomes the run's wait. True = stopped;
        False when nothing is parked or waiting any more (a question was answered while the run went on)."""
        self.run.refresh()
        if self.run.state["waiting"] is not None:
            return True
        parked = self.run.state.get("parked") or {}
        items = [item for key, item in parked.items() if key.startswith(prefix + "/")]
        if not items:
            return False
        item = items[0]
        self.run.emit("hitl_raised", kind=item["kind"], key=item["key"], phase=item["phase"], summary=item["summary"],
                      questions=item["questions"], inbox=str(self.run.inbox_path(item["key"])), promoted=True,
                      notified=True)
        self.run.refresh()
        if self.run.state["waiting"] is not None:
            self.handled_waits.add(wait_id(self.run.state["waiting"]))
        notify_run(self.cfg, self.run, f"No runnable task remains: {len(items)} parked stop(s) wait.")
        return True

    # ------------------------------------------------------------------ parking a task's stop

    def _task_outcome(self, tkey: str, run_task: Callable[[], Outcome]) -> Settled:
        """Run the task, and settle a stop it ends on (`_settle_task_stop`)."""
        if run_task() != "stopped":
            return "done"
        return self._settle_task_stop(tkey, run_task)

    def _settle_task_stop(self, tkey: str, rerun: Callable[[], Outcome]) -> Settled:
        """Settle the stop task `tkey` just ended on: the resolver first (the task runs again when it clears the stop),
        then a park. A stop that does neither stays the run's wait, and a person is told of it once, here, when its
        raise left that to the runner. Every wait looked at is `handled`, so `pipeline.walk` does not take it over."""
        resolver = Resolver(self.cfg, self.run, self)  # `self` is the Executor
        while True:
            self.run.refresh()
            wait = self.run.state["waiting"]
            if (halted(self.run.state["status"]) or wait is None or not under(str(wait.get("key")), tkey)
                    or self.handled(wait)):
                return "stopped"
            if resolver.take_over(notify=False):
                if rerun() != "stopped":
                    return "done"
                continue
            self.run.refresh()
            now = self.run.state["waiting"]
            if now is not None and wait_id(now) != wait_id(wait):
                continue  # the resolver raised a stop of its own, or handed this one over: settle that one
            if now is None or halted(self.run.state["status"]):
                return "stopped"
            self.handled_waits.add(wait_id(wait))
            if self._park(tkey, wait):
                return "parked"
            self._tell_once(wait)
            return "stopped"

    def _tell_once(self, wait: dict) -> None:
        """Tell a person of a wait raised quietly, once: `hitl_notified` keeps that on the wait, so no later walk (a
        fresh executor) or restarted runner tells them again. A promoted wait was told as it was promoted."""
        if wait.get("notified") or wait.get("promoted"):
            return
        notify_run(self.cfg, self.run, notice_text(wait) or f"{wait['key']} needs a decision")
        self.run.emit("hitl_notified", key=wait["key"])

    def _park(self, tkey: str, wait: dict) -> bool:
        """Park the stop `wait` of task `tkey` and shelve the task's work, when the task may park and some other task
        can still run, or another task is already parked (the walk then promotes the first parked stop, which a person
        settling any other one demotes again). False changes nothing. The order matters to a runner killed half way:
        the shelf is written before `step_parked`, and the paths go back to `HEAD` only after it (`_finish_shelving`
        ends that on resume).

        A member of a batch of several is split out of it first (`_split_out`) and parks alone, unless it is the
        batch's last, whose review is the only one of the members committed before it: that one stops.

        A guard stop's forbidden paths stay in the shelf commit, recoverable from its ref, but are not `shelved`: they
        go back to the runner's `HEAD` after `step_parked` (once `park_wait` has recorded it), recorded as
        `forbidden_reverted` (as `Resolver._revert` does), so the task never gets them back and its restart is not
        refused for them again. A runner killed in between has `_finish_shelving` do it on resume."""
        kind, key = str(wait.get("kind")), str(wait.get("key"))
        match = TASK_N.search(key)
        if match is None or not parks_first(self.cfg, kind, key):
            return False
        events = self.run.events.read()
        if kind == GUARD_KIND and not self._guard_parks(events, key):
            return False
        n = int(match[1])
        batch = (self._batch_of or {}).get(n) or []
        if len(batch) > 1 and n == batch[-1]:  # its review is the only one of the members committed before it
            return False
        rel = self.ctx.values.get("plan") or ""
        plan = self.worktree / rel if rel else None
        if plan is None or not plan.is_file():
            return False
        prefix = tkey.rsplit("/task-", 1)[0]
        tasks = sources.parse_plan(plan)
        done = self._walk_done(tasks, prefix)
        view = [dataclasses.replace(t, checked=t.n in done, deferred=False) for t in tasks]  # open = not done
        parked = self._parked_numbers(prefix) | {n}
        held = park.held_tasks(view, parked, done)
        if not any(t.n not in done and t.n not in held for t in view) and parked == {n}:
            return False  # nothing else can run and nothing else is parked: it would only be promoted back at once
        tree = snapshot(self.worktree)
        theirs = self._held_paths(tkey)  # files an older engine's park left in the tree: not this task's
        changed = [p for p in changed_paths(self.worktree, "HEAD^{tree}", tree) if p not in theirs]
        forbidden = self._forbidden_tripped(events, key) if kind == GUARD_KIND else []
        paths = [p for p in changed if p not in forbidden]
        aside = [p for p in changed if p in forbidden]
        shelf, ref = None, ""
        if changed:
            try:  # a ref name git refuses is no shelf either
                ref = shelf_ref(self.run.id, tkey)
                shelf = shelve(self.worktree, tree, ref, f"Shelve {tkey}")
            except (GitError, ValueError, subprocess.CalledProcessError):
                return False  # no shelf, no park: the work stays in the tree and the stop stays the run's wait
        if len(batch) > 1:  # before `step_parked`: a runner killed between never leaves a parked task in a batch
            self._split_out(prefix, n)
        note = ""
        if aside and shelf:
            shown = ", ".join(f"`{p}`" for p in aside)
            note = (f"The edit to {shown}, which no agent may touch in a run, was set aside: the runner put "
                    f"{'it' if len(aside) == 1 else 'them'} back as at `HEAD`, and the task will not get the edit back. "
                    f"It is kept in `{ref}` (commit {shelf[:12]}) if you want it.")
        classes = [e for e in events if e["type"] == "stop_classified" and e.get("key") == key]
        raised = [e for e in events if e["type"] == "hitl_raised" and e.get("key") == key]
        extra = str(raised[-1].get("extra") or "") if raised else ""
        park_wait(self.cfg, self.run, wait, blast_radius=park.blast_radius(view, parked, n, done), shelf=shelf,
                  shelved=paths, stop_class=classes[-1].get("stop_class") if classes else None,
                  extra="\n\n".join(part for part in (note, extra) if part))
        restore_paths(self.worktree, paths, "HEAD")
        if aside and shelf:
            self._set_forbidden_aside(key, aside)
        return True

    def _set_forbidden_aside(self, key: str, paths: list[str]) -> None:
        """Put a guard park's forbidden paths back as at the runner's `HEAD`, recorded as `Resolver._revert` does."""
        restore_paths(self.worktree, paths, str(runner_head(self.run) or "HEAD"))
        self.run.emit("forbidden_reverted", key=key, paths=paths)

    @staticmethod
    def _forbidden_tripped(events: list[dict], key: str) -> list[str]:
        """The forbidden paths the last guard trip on `key` named."""
        tripped = [e for e in events if e["type"] == "guard_tripped" and e.get("key") == key]
        violations = (tripped[-1].get("violations") or []) if tripped else []
        return [str(v.get("detail")) for v in violations if isinstance(v, dict) and v.get("kind") == FORBIDDEN]

    def _guard_parks(self, events: list[dict], key: str) -> bool:
        """A guard stop parks only when its last trip names forbidden paths alone and `HEAD` is still the one the
        runner recorded: after an agent moved `HEAD`, every later task commit would be refused."""
        tripped = [e for e in events if e["type"] == "guard_tripped" and e.get("key") == key]
        violations = (tripped[-1].get("violations") or []) if tripped else []
        if not violations or any(not isinstance(v, dict) or v.get("kind") != FORBIDDEN for v in violations):
            return False
        try:
            return head(self.worktree) == runner_head(self.run)
        except (GitError, subprocess.CalledProcessError):
            return False

    def _walk_done(self, tasks: list[sources.PlanTask], prefix: str) -> set[int]:
        """The tasks this walk will not run again: those that are not open, or in a refine round those it does not
        send back and those already committed in the round (a task never committed counts by its boxes)."""
        phase = self.cfg.phases.get(prefix.split("/")[0])
        refine = self._refine_round(phase) if phase is not None else 0
        if not refine:
            return {t.n for t in tasks if not t.open}
        done: set[int] = set()
        for task in tasks:
            tkey = f"{prefix}/task-{task.n}"
            if self._committed(tkey):
                if not self._sent_back(tkey) or self._committed(tkey, refine):
                    done.add(task.n)
            elif not task.open:
                done.add(task.n)
        return done

    def _parked_numbers(self, prefix: str) -> set[int]:
        """The task numbers with a parked stop under `prefix`."""
        found = set()
        for key in self.run.state.get("parked") or {}:
            match = TASK_N.search(key)
            if match is not None and key.startswith(f"{prefix}/task-"):
                found.add(int(match[1]))
        return found

    def _open_shelf(self, tkey: str) -> dict | None:
        """The last `step_parked` of task `tkey` with a shelf, unless a `unit_unparked` for that shelf came after it."""
        events = self.run.events.read()
        last = None
        for event in events:
            if event["type"] == "step_parked" and under(str(event.get("key") or ""), tkey) and event.get("shelf"):
                last = event
        if last is None:
            return None
        if any(e["type"] == "unit_unparked" and e.get("shelf") == last["shelf"] and e["seq"] > last["seq"]
               for e in events):
            return None
        return last

    def _unshelve(self, tkey: str) -> bool:
        """Apply task `tkey`'s open shelf back before the task runs again. False = stopped: on a shelf that no
        longer applies on top of `HEAD` (nothing is changed, and the stop on `<tkey>/unshelve` names the paths and
        the ref), or while any wait is pending. Approving that stop goes on with the tree as the person left it."""
        item = self._open_shelf(tkey)
        if item is None:
            return True
        self.run.refresh()
        ukey = f"{tkey}/{UNSHELVE}"
        waiting = self.run.state["waiting"]
        if waiting is not None:  # nothing is applied while a person is needed
            if waiting.get("key") == ukey:
                self.handled_waits.add(wait_id(waiting))
            return False
        shelf, paths = str(item["shelf"]), [str(p) for p in item.get("shelved") or []]
        ref = shelf_ref(self.run.id, tkey)
        try:
            conflicts, why = unshelve(self.worktree, shelf, paths), ""
        except GitError as exc:
            conflicts, why = sorted(paths), f" ({clean_fact(str(exc))})"
        approvals = [e for e in self.run.events.read() if e["type"] == "hitl_approved" and e.get("key") == ukey
                     and e["seq"] > item["seq"]]
        if conflicts and not approvals:
            shown = ", ".join(conflicts[:SHOWN_PATHS]) + (
                f" and {len(conflicts) - SHOWN_PATHS} more" if len(conflicts) > SHOWN_PATHS else "")
            raise_hitl(self.cfg, self.run, "blocked", ukey,
                       f"The work {tkey} shelved when it parked no longer applies on top of HEAD{why}: {shown}. "
                       f"Nothing was changed. It is kept in {ref} (commit {shelf[:12]}; `git diff {shelf[:12]}^ "
                       f"{shelf[:12]}` shows it): bring in what you want of it, then approve, and the task runs again "
                       f"on the tree as you leave it.", notify=True)
            self.run.refresh()
            if self.run.state["waiting"] is not None:
                self.handled_waits.add(wait_id(self.run.state["waiting"]))
            return False
        at = head(self.worktree)  # the task's work now sits uncommitted on top of it: where its review range starts
        if conflicts:
            self.run.emit("unit_unparked", key=item["key"], shelf=shelf, paths=paths, conflict=True,
                          by=str(approvals[-1].get("by") or ""), head=at)
        else:
            self.run.emit("unit_unparked", key=item["key"], shelf=shelf, paths=paths, conflict=False, head=at)
            if not self._set_aside(shelf, paths):  # a shelf holding an edit set aside stays, so it can be recovered
                drop_shelf(self.worktree, ref)
        if ukey in self.run.state["steps"]:
            self.run.emit("step_finished", key=ukey, status="done", summary="the shelved work was settled")
        return True

    def _set_aside(self, shelf: str, paths: list[str]) -> bool:
        """Whether the shelf commit holds changes beyond `paths` (a guard park's forbidden edit); True when git
        cannot tell, so the ref is kept."""
        try:
            return bool(set(changed_paths(self.worktree, f"{shelf}^", shelf)) - set(paths))
        except (GitError, subprocess.CalledProcessError):
            return True

    def _finish_shelving(self, prefix: str) -> None:
        """End a park a runner died in after `step_parked`: every shelved path of a still parked task that still holds
        the shelved work goes back to `HEAD`, before any task runs, so no other task's commit takes it, and so does a
        guard park's forbidden edit it had not yet set aside (`forbidden_reverted`). A path that changed since (a
        later task's edit) is left alone, and so is a shelf git can no longer read."""
        tkeys = {key[: m.end() - 1] for key in self.run.state.get("parked") or {}
                 if key.startswith(prefix + "/") and (m := TASK_N.search(key)) is not None}
        for tkey in sorted(tkeys):
            item = self._open_shelf(tkey)
            if item is None:
                continue
            try:
                tree = snapshot(self.worktree)
                differs = set(changed_paths(self.worktree, "HEAD^{tree}", tree))
                moved = set(changed_paths(self.worktree, str(item["shelf"]), tree))
            except (GitError, subprocess.CalledProcessError):
                continue
            stale = [str(p) for p in item.get("shelved") or [] if p in differs and p not in moved]
            if stale:
                restore_paths(self.worktree, stale, "HEAD")
            if item.get("kind") == GUARD_KIND:
                key = str(item["key"])
                aside = [p for p in self._forbidden_tripped(self.run.events.read(), key)
                         if p in differs and p not in moved]
                if aside:
                    self._set_forbidden_aside(key, aside)

    def _task_extra(self, task: sources.PlanTask, rel: str) -> dict[str, str]:
        """A task's placeholder values; `task_files` (its `Files:` paths, one a line) seeds its context pack."""
        return {"task_n": str(task.n), "task_title": f"Task {task.n}: {task.title}", "task_text": task.text,
                "plan": rel, "task_files": "\n".join(sources.task_files(task))}

    def _impl_step(self, step: Step, small: dict, task_text: str = "") -> Step:
        """The implementer's step: the `small_plan` variant when it is active, with the `task_briefs` the task names."""
        if small.get("active") and small.get("skill"):
            step = dataclasses.replace(step, skill=str(small["skill"]), prompt=small.get("prompt", step.prompt),
                                       brief=brief_files(small.get("brief"), "small_plan.brief"))
        named = [name for needle, name in step.task_briefs.items() if needle in task_text]
        return dataclasses.replace(step, task_brief=list(dict.fromkeys(named)))

    def _task_agent(self, phase: Phase, step: Step, key: str, extra: dict[str, str],
                    share: str | None = None, review: bool = False) -> Outcome:
        """One task agent step: decisions recorded first, then `run_agent_step` (refine mode in a refine round
        for the implementer; a reviewer always gets the review prompt, so it can never answer `unchanged`)."""
        if self.record_decisions(phase, key) == "stopped":
            return "stopped"
        self.run.refresh()
        rec = self.run.state["steps"].get(key) or {}
        refine = not review and self._refine_round(phase) and bool(rec.get("session_id") or rec.get("result"))
        return self.run_agent_step(phase, step, key, extra=extra, mode="refine" if refine else "first",
                                   share_session_of=share)

    def _run_task(self, phase: Phase, step: Step, plan: Path, rel: str, task: sources.PlanTask, tkey: str,
                  small: dict, share: str | None, round_: int = 0, batch: list[sources.PlanTask] | None = None,
                  prefix: str = "", carried: bool = False) -> Outcome:
        """Implementer, reviewer, commit. In refine round `round_`, the same in the task's own sessions.

        In a batch (`step.batch`), a member after the first continues the previous member's session on the
        short `batch.prompt`, members before the last are committed without a review, and the last one's
        review covers every member, from where the first one started."""
        impl_step = self._impl_step(step, small, task.text)
        continues = bool((self.run.state["steps"].get(share) or {}).get("session_id")) if share else False
        if batch and continues and step.batch and step.batch.get("prompt"):
            impl_step = dataclasses.replace(impl_step, prompt=str(step.batch["prompt"]), continuation=True)
        elif continues and (carried or (small.get("active") and small.get("shared_session"))):  # it holds the skill
            impl_step = dataclasses.replace(impl_step, continuation=True)
        extra = self._task_extra(task, rel)
        if self._task_agent(phase, impl_step, f"{tkey}/implement", extra, share) != "done":
            return "stopped"
        open_findings: list[dict] = []
        review = step.review if not small.get("active") or small.get("review") else None
        last = not batch or task.n == batch[-1].n
        if review is not None and last and (dropped := self._route_drops_review(tkey, batch, prefix)):
            self._skip_review(tkey, dropped, round_)
            review = None  # the task commits as a small plan's does with `review: false`
        if round_ and self._changed_nothing(tkey):  # nothing to review or gate: the tree passed before
            review_key = f"{tkey}/review"
            if review is not None and not any(e["type"] == "review_skipped" and e.get("key") == review_key
                                              for e in self._round_events(phase)):
                self.run.emit("review_skipped", key=review_key, reason="unchanged", round=round_)
            return self._commit_task(plan, task, tkey, [], round_, gates=None, phase=phase)
        if review is not None and last:
            if (self.run.state["steps"].get(f"{tkey}/review") or {}).get("status") == "skipped":
                # skipped earlier in the round, but the tree changed since (a human edited at a stop): review it
                self.run.emit("step_retry", key=f"{tkey}/review", reason="the tree changed since the review was skipped")
            start = None
            rextra = extra
            if batch and len(batch) > 1:
                start = self._task_start(phase, f"{prefix}/task-{batch[0].n}/implement")
                numbers = [t.n for t in batch]  # a batch a member was split out of is no range
                shown = (f"{batch[0].n}-{task.n}" if numbers == list(range(batch[0].n, task.n + 1))
                         else ", ".join(str(m) for m in numbers))
                rextra = {**extra, "task_title": f"Tasks {shown} (" + "; ".join(t.title for t in batch) + ")",
                          "task_text": "\n\n".join(t.text for t in batch),
                          "task_files": "\n".join(dict.fromkeys(p for t in batch for p in sources.task_files(t)))}
            outcome, open_findings = self._review_task(phase, impl_step, review, tkey, extra, rextra, start)
            if outcome != "done":
                return "stopped"
        return self._commit_task(plan, task, tkey, open_findings, round_, gates=impl_step.gates, phase=phase)

    def _route_drops_review(self, tkey: str, batch: list[sources.PlanTask] | None, prefix: str) -> str | None:
        """The name of the run's applied route profile when it drops this task's review, else None. A task keeps its
        review under a profile with `per_task_review`, under the security overlay, when the plan sizer flagged `risk`,
        and when it has no plan-sizer answers (`route.reviews_task`); a batch's one review is kept for any member's."""
        record = self.run.state.get("route")
        profile = route.applied(self.cfg, record)
        if profile is None or profile.per_task_review or not isinstance(record, dict):
            return None
        members = [f"{prefix}/task-{t.n}" for t in batch] if batch and prefix else [tkey]
        sized = self._sized_answers({f"{key}/implement" for key in members})
        security = overlays.security_path(self.cfg, self.ctx)
        if any(route.reviews_task(profile, answers, security) for answers in sized.values()):
            return None
        return str(record["profile"])

    def _skip_review(self, tkey: str, profile: str, round_: int = 0) -> None:
        """Record once that the run's route profile `profile` drops task `tkey`'s review."""
        review_key = f"{tkey}/review"
        reason = f"route profile {profile}"
        if not any(e["type"] == "review_skipped" and e.get("key") == review_key and e.get("reason") == reason
                   for e in self.run.events.read()):
            self.run.emit("review_skipped", key=review_key, reason=reason, round=round_)

    def _sized_answers(self, keys: set[str]) -> dict[str, dict[str, str] | None]:
        """Each step key's answers from its latest `effort_decided` (`sizing.parse_answers`), None when it has none."""
        raw: dict[str, object] = dict.fromkeys(keys)
        for event in self.run.events.read():
            if event["type"] == "effort_decided" and event.get("key") in keys:
                raw[event["key"]] = event.get("answers")
        return {key: sizing.parse_answers(value) for key, value in raw.items()}

    def _plan_flags_risk(self, plan: Path, prefix: str) -> bool:
        """Whether the plan sizer flagged `risk` for any open task of `plan`."""
        try:
            keys = {f"{prefix}/task-{task.n}/implement" for task in sources.parse_plan(plan) if task.open}
        except (OSError, ValueError):
            return False
        return any(answers is not None and sizing.flags(answers)["risk"]
                   for answers in self._sized_answers(keys).values())

    def _refine_task(self, phase: Phase, step: Step, plan: Path, rel: str, task: sources.PlanTask, tkey: str,
                     small: dict, round_: int) -> Outcome:
        """A rejected build phase: the task runs again as on the first pass, its implementer resuming its
        own session with the note and a fresh reviewer on the refine diff, and is committed on top."""
        return self._run_task(phase, step, plan, rel, task, tkey, small, None, round_)

    # ------------------------------------------------------------------ review

    def _review_task(self, phase: Phase, impl_step: Step, review: Step, tkey: str, extra: dict[str, str],
                     review_extra: dict[str, str] | None = None,
                     start_sha: str | None = None) -> tuple[Outcome, list[dict]]:
        """`("done", open findings)` once the task may be committed; ("stopped", []) when a human is needed.
        A batch's review passes the range's start (its first member's) and the batch's title and texts.

        A wave member's range holds only its own files (`_review_range`), and its fix may change only those: any other
        path it changed goes back to how it was before the fix (`WaveLane.wave_revert_strays`, against `_fix_base`)."""
        impl_key, review_key = f"{tkey}/implement", f"{tkey}/review"
        owned = self._wave_scope(phase, tkey)
        rextra = {**(review_extra or extra), **self._review_range(phase, tkey, start_sha, owned)}
        first = self._review_round(phase, review, review_key, rextra, 1)
        if first is None:
            return "stopped", []
        if not first:
            return "done", []
        base = self._fix_base(phase, tkey) if owned is not None else None
        fixed = self._fix_round(phase, impl_step, impl_key, extra, first, base=base)
        if owned is not None and base is not None:  # a fix that stopped too: a park or another commit must not take it
            self.wave_revert_strays(tkey, owned, base)
        if fixed != "done":
            return "stopped", []
        second = self._review_round(phase, review, review_key, rextra, 2)
        if second is None:
            return "stopped", []
        if not second:
            return "done", []
        approved_by = self._unresolved_approver(phase, review_key)
        if approved_by is None:
            queued = self._queue_unresolved(review_key, second)
            if queued is not None:
                return "done", queued
            self._raise_unresolved(review_key, tkey, second)
            return "stopped", []
        last = self._review_round(phase, review, review_key, rextra, 3)
        if last is None:
            return "stopped", []
        if last and approved_by == AUTO_BY:  # the runner may ask for one more look; only a human accepts findings
            queued = self._queue_unresolved(review_key, last)
            if queued is not None:
                return "done", queued
            self._raise_unresolved(review_key, tkey, last)
            return "stopped", []
        return "done", last

    def _queue_unresolved(self, review_key: str, findings: list[dict]) -> list[dict] | None:
        """`residual_findings: issue`: the findings a task's review still holds, when `autonomy.queues` lets them go
        on, are recorded as `findings_queued` (each with its digest, keyed by the review step) for `finish` to file as
        issues, and returned for the task's commit. None when a person has to decide."""
        blocking = blocking_of(self.cfg, findings)
        security = overlays.security_path(self.cfg, self.ctx)
        if not queues(self.cfg, self.run.state["pipeline"], security, blocking):
            return None
        keyed = [{**f, "key": review_key} for f in blocking]
        self.run.emit("findings_queued", key=review_key,
                      findings=[{**f, "digest": finding_issues.digest(self.run.id, f)} for f in keyed])
        return findings

    def _raise_unresolved(self, review_key: str, tkey: str, findings: list[dict]) -> None:
        if not self._waiting_on(review_key):
            lines = "\n".join(finding_line(f) for f in findings)
            raise_hitl(self.cfg, self.run, "review_unresolved", review_key,
                       f"{len(findings)} blocking review finding(s) are still open after the fix rounds in {tkey}.",
                       extra=f"### Open findings\n\n{lines}")

    def _wave_scope(self, phase: Phase, tkey: str) -> list[str] | None:
        """The files a wave member's review and fix are held to (`WaveLane.wave_owned`), on the first pass only; None
        for a task in no wave, and in a refine round, where the task's range starts at its own refine session."""
        return None if self._refine_round(phase) else self.wave_owned(tkey)

    def _review_range(self, phase: Phase, tkey: str, start_sha: str | None = None,
                      owned: list[str] | None = None) -> dict[str, str]:
        """The review's `task_start_sha` and `diff_range`: from where the task started (`start_sha`, else
        `_task_start`), and for a wave member (`owned`, its files) cut to those files, so the wave's other members'
        work, committed or not, is not in it. Each file is a `:(literal)` pathspec, so git's pathspec magic in a path
        a plan names cannot widen the range."""
        sha = start_sha or self._task_start(phase, f"{tkey}/implement")
        if not owned:
            return {"task_start_sha": sha, "diff_range": f"{sha}..worktree"}
        return {"task_start_sha": f"{sha} -- {' '.join(shlex.quote(f':(literal){p}') for p in owned)}",
                "diff_range": f"{sha}..worktree, limited to {', '.join(owned)}"}

    def _fix_base(self, phase: Phase, tkey: str) -> dict[str, str]:
        """The tree and `HEAD` a wave member's fix is checked against: before its review reopen, the tree now (the
        reopen records it); then the last one recorded, unless a stop of the task was settled since (a person's answer,
        approval or retry, or its shelf applied back, after other tasks committed): the tree then holds what is not the
        fix's, so it is taken again and recorded (`fix_rebased`)."""
        impl_key = f"{tkey}/implement"
        events = self._round_events(phase)
        base = None
        for event in events:
            if event.get("key") == impl_key and (event["type"] == "fix_rebased" or (
                    event["type"] == "step_reopened" and event.get("reason") == "review")):
                base = event
        if base is not None and not any(e["type"] in FIX_SETTLED and e["seq"] > base["seq"]
                                        and under(str(e.get("key") or ""), tkey) for e in events):
            return {"tree": str(base.get("tree") or ""), "head": str(base.get("head") or "")}
        now = {"tree": snapshot(self.worktree), "head": head(self.worktree)}
        if base is not None:
            self.run.emit("fix_rebased", key=impl_key, **now)
        return now

    def _task_start(self, phase: Phase, impl_key: str) -> str:
        """Where the task's diff starts: `HEAD` when its implementer started (in a refine round: started
        refining), or the later of when it was last rebased and when its shelf was last applied back (`unit_unparked`
        `head`: other tasks committed while it was parked), so the range holds this task's work only."""
        tkey = impl_key.rsplit("/", 1)[0]
        sha = ""
        for event in self._round_events(phase):
            if event["type"] == "unit_unparked" and event.get("head") and under(str(event.get("key") or ""), tkey):
                sha = str(event["head"])
                continue
            if event.get("key") != impl_key:
                continue
            if event["type"] == "step_started" and not sha:
                sha = str(event.get("start_head") or "")
            elif event["type"] == "step_rebased":
                sha = str(event.get("start_head") or sha)
        return sha

    def _review_round(self, phase: Phase, review: Step, key: str, extra: dict[str, str],
                      round_: int) -> list[dict] | None:
        """Round `round_`'s blocking findings (recorded once as `review_result`); None = stopped.

        A round that has not started gets a fresh session: `step_retry`, not a resume, so the earlier
        verdict reaches the reviewer only as the findings in its prompt. A stop inside a round
        resumes that round's own session, unless the task's shelf was applied back since that session started:
        `HEAD` moved under it, so a fresh session gets the range as it is now."""
        results = [e for e in self._round_events(phase) if e["type"] == "review_result" and e.get("key") == key]
        if len(results) >= round_:
            return list(results[round_ - 1].get("blocking_findings") or [])
        settled = ""
        if results and not self._reviewer_started_since(key, results[-1]):
            self.run.emit("step_retry", key=key, reason="re-review", round=round_)
        elif self._unshelved_since_reviewer(key):
            settled = self._settled_stop_text(key)  # what the person said at the stop, which a resume would have sent
            self.run.emit("step_retry", key=key, reason="unshelved on a new HEAD", round=round_)
        earlier = "\n\n".join(p for p in (self._earlier_findings(phase, key, results), settled) if p)
        extra = {**extra, "earlier_findings": earlier}
        if self._task_agent(phase, review, key, extra, review=True) != "done":
            return None
        try:  # `unchanged` is no review: it is refused like any unreadable result
            findings = read_result(self.run.result_path(key)).findings
        except ResultError as exc:  # never a clean review: approving reruns the reviewer for a readable result
            if not self._waiting_on(key):
                raise_hitl(self.cfg, self.run, "blocked", key,
                           f"The review of {key} finished, but its result cannot be read: {exc}.")
            return None
        blocking = blocking_of(self.cfg, findings)
        self.run.emit("review_result", key=key, round=round_, findings=findings, blocking=len(blocking),
                      blocking_findings=blocking, tree=snapshot(self.worktree))
        return blocking

    def _unshelved_since_reviewer(self, key: str) -> bool:
        """Whether the task's shelf was applied back (`unit_unparked`) after review `key`'s session last started."""
        tkey = key.rsplit("/", 1)[0]
        started = 0
        unparked = 0
        for event in self.run.events.read():
            if event["type"] == "agent_started" and event.get("step") == key:
                started = event["seq"]
            elif event["type"] == "unit_unparked" and under(str(event.get("key") or ""), tkey):
                unparked = event["seq"]
        return bool(started) and unparked > started

    def _settled_stop_text(self, key: str) -> str:
        """A person's answers to, or note on approving, the stop of `key`'s last session, as text for a fresh one."""
        answers: dict = {}
        note = ""
        for event in self.run.events.read():
            if event["type"] == "agent_started" and event.get("step") == key:
                answers, note = {}, ""
            elif event["type"] == "hitl_answered" and event.get("key") == key:
                answers = dict(event.get("answers") or {})
            elif event["type"] == "hitl_approved" and event.get("key") == key:
                note = str(event.get("note") or "")
        parts = []
        if answers:
            lines = "\n".join(f"{qid}: {text}" for qid, text in answers.items())
            parts.append(f"The last review session of this task stopped with questions, answered:\n\n{lines}")
        if note:
            parts.append(f"A human looked at the last review session's stop and said: {note}")
        return "\n\n".join(parts)

    def _reviewer_started_since(self, key: str, result: dict) -> bool:
        return any(e["type"] == "agent_started" and e.get("step") == key and e["seq"] > result["seq"]
                   for e in self.run.events.read())

    def _earlier_findings(self, phase: Phase, key: str, results: list[dict]) -> str:
        """What a re-review of a task is told: the last round's blocking findings, and a human's note on them."""
        if not results:
            return ""
        approvals = [e for e in self._round_events(phase) if e["type"] == "hitl_approved" and e.get("key") == key
                     and e.get("kind") == "review_unresolved" and e.get("note")]
        return earlier_review(list(results[-1].get("blocking_findings") or []), approvals[-1]["note"] if approvals else None)

    def _earlier_step_review(self, key: str, note: str | None) -> str:
        """What a review step of a rejected phase is told: its last blocking findings and the rejection note."""
        try:
            findings = read_result(self.run.result_path(key), refine=True).findings
        except ResultError:  # the note still reaches the reviewer
            findings = []
        return earlier_review(blocking_of(self.cfg, findings), note)

    def _fix_round(self, phase: Phase, impl_step: Step, impl_key: str, extra: dict[str, str],
                   blocking: list[dict], base: dict[str, str] | None = None) -> Outcome:
        """The one round in which the implementer's session gets the blocking findings back. `base` (a wave member's:
        the tree and `HEAD` before the fix) is kept on the reopen, so a later walk checks the fix against it."""
        reopened = any(e["type"] == "step_reopened" and e.get("key") == impl_key and e.get("reason") == "review"
                       for e in self._round_events(phase))
        self.run.refresh()
        status = (self.run.state["steps"].get(impl_key) or {}).get("status")
        if reopened and status in DONE_STATUSES:
            return "done"
        if not reopened:
            findings = "\n".join(finding_line(f) for f in blocking)
            name = self.cfg.skills_map.get("review_feedback")  # read from the main checkout, never the worktree
            skill = skill_text(self.cfg, self.ctx.repo, name) if name else None
            note = (f"Use the `{name}` skill: its full text is below, so do not load it.\n\n" if skill is not None else "")
            note += (f"A reviewer found blocking problems in your change:\n\n"
                     f"{findings}\n\nCheck each one against the code; fix the ones that hold (with a test where it "
                     f"fits), say in your summary why any does not, then run the gates.")
            if skill is not None:
                note += f"\n\n{skill}"
            self.run.emit("step_reopened", key=impl_key, reason="review", round=1, note=note, **(base or {}))
        return self._task_agent(phase, impl_step, impl_key, extra)

    def _unresolved_approver(self, phase: Phase, review_key: str) -> str | None:
        """Who last approved going on past open findings: a human's approval wins over the runner's."""
        approvers = [str(e.get("by")) for e in self._round_events(phase) if e["type"] == "hitl_approved"
                     and e.get("key") == review_key and e.get("kind") == "review_unresolved"]
        humans = [by for by in approvers if by != AUTO_BY]
        return humans[-1] if humans else (AUTO_BY if approvers else None)

    # ------------------------------------------------------------------ the task commit

    def _commit_task(self, plan: Path, task: sources.PlanTask, tkey: str, open_findings: list[dict],
                     round_: int = 0, gates: str | list[str] | None = None, phase: Phase | None = None) -> Outcome:
        """Tick the task's boxes and commit them with the task's work in one commit, once the gates
        hold for the tree being committed."""
        if self._committed(tkey, round_):
            return "done"
        commit_key = f"{tkey}/commit"
        self.run.refresh()
        if self.run.state["waiting"] is not None:
            return "stopped"
        if gates and not self._gates_hold(tkey, commit_key, gates):
            return "stopped"
        sources.tick_task(plan, task.n)
        subject = f"Task {task.n}: {task.title}"
        refine = current_refine(self.run, phase.name) if phase is not None and round_ else None
        if refine is not None:
            subject = refine_subject(f"Task {task.n}", task.title)
        held = self._held_paths(tkey)
        paths = None
        if held:
            changed = changed_paths(self.worktree, "HEAD^{tree}", snapshot(self.worktree))
            paths = [p for p in changed if p not in held]
        try:
            message = self._task_message(subject, tkey, open_findings, refine)
            sha = commit(self.worktree, message, self.cfg, paths=paths, expected_head=runner_head(self.run),
                         forbid=vuln.run_forbidden(self.cfg, self.run))
        except CommitRejected as exc:
            raise_hitl(self.cfg, self.run, "guard_violation", commit_key, f"Guard violation in {commit_key}: {exc.kind}: {exc}")
            return "stopped"
        except NothingToCommit:
            sha = None
        self.run.emit("task_committed", key=tkey, n=task.n, title=task.title, sha=sha, round=round_)
        if sha:
            self.run.emit("step_committed", key=tkey, sha=sha, summary=subject)
        if commit_key in self.run.state["steps"]:
            self.run.emit("step_finished", key=commit_key, status="done", summary=subject, sha=sha)
        return "done"

    def _gates_hold(self, tkey: str, commit_key: str, gates: str | list[str]) -> bool:
        """The implementer's gates hold for the tree about to be committed. They run again unless the tree
        is the one they last passed on: a human may edit before approving a stop, and a reviewer could
        edit too. A wave member's projected row also holds for a tree that differs from the wave's only by the boxes
        the runner ticked and committed for the members before it (`WaveLane.wave_gated`). A failure is a
        `gate_failed` stop on `<task>/commit`; approving it runs them again."""
        tree = snapshot(self.worktree)
        finished = [e for e in self.run.events.read()
                    if e["type"] == "step_finished" and e.get("key") == f"{tkey}/implement" and e.get("status") == "done"]
        if finished and (finished[-1].get("tree") == tree or self.wave_gated(finished[-1], tree)):
            return True
        results = run_gates_reusing(self.cfg, self.run, commit_key, gates, self.worktree,
                                    self.run.gate_log_dir(commit_key), tree)
        record_results(self.run, commit_key, results, tree)
        if gates_ok(results):
            return True
        failed = [r for r in results if not (r.passed or r.skipped)]
        raise_hitl(self.cfg, self.run, "gate_failed", commit_key,
                   f"Gates failed before committing {tkey}: {', '.join(r.name for r in failed)}.",
                   extra=self._gate_report(failed))
        return False

    def _held_paths(self, tkey: str) -> set[str]:
        """Files other parked tasks changed before they parked, and the files the other uncommitted members of the
        task's wave own (`WaveLane.wave_held`): theirs to commit, never this task's. A park stops holding once its task
        commits after it (a task committed earlier can park in a refine round)."""
        events = self.run.events.read()
        last_commit = {e.get("key"): e["seq"] for e in events if e["type"] == "task_committed"}
        held: set[str] = set()
        for event in events:
            if event["type"] != "step_parked":
                continue
            task = str(event.get("key", "")).rsplit("/", 1)[0]
            if task != tkey and last_commit.get(task, 0) < event["seq"]:
                held.update(event.get("paths") or [])
        return held | self.wave_held(tkey)

    def _task_message(self, subject: str, tkey: str, open_findings: list[dict], refine: dict | None = None) -> str:
        parts = [subject]
        summary = str((self.run.state["steps"].get(f"{tkey}/implement") or {}).get("result") or "").strip()
        if summary:
            parts.append(summary)
        decisions = self._body_answers(tkey)
        if decisions:
            parts.append("Decisions:\n" + "\n".join(decisions))
        if open_findings:
            queued = any(e["type"] == "findings_queued" and e.get("key") == f"{tkey}/review"
                         for e in self.run.events.read())
            heading = "Open review findings to be filed as issues:" if queued else "Open review findings accepted by a human:"
            parts.append(heading + "\n" + "\n".join(finding_line(f) for f in open_findings))
        if refine is not None:
            parts.append(refine_note_block(refine))
        return "\n\n".join(parts)

    def _record_mode(self) -> dict[str, str]:
        return {**DEFAULT_RECORD, **(self.cfg.hitl.get("record_decisions") or {})}

    def _body_answers(self, tkey: str) -> list[str]:
        """Answers to the task's questions whose kind goes in the commit body (`ambiguity`, `review_dispute`, `boundary`)."""
        mode = self._record_mode()
        events = self.run.events.read()
        lines = []
        for answered in events:
            if answered["type"] != "hitl_answered" or not str(answered.get("key", "")).startswith(tkey + "/"):
                continue
            answers = answered.get("answers") or {}
            for q in _questions_for(events, answered):
                kind = q.get("kind", "other")
                if mode.get(kind) == "commit_body" and not answered.get("record") and answers.get(q["id"]):
                    lines.append(f"- {q['id']} ({kind}): {' '.join(str(q.get('question', '')).split())} "
                                 f"→ {answers[q['id']]}")
        return lines

    # ------------------------------------------------------------------ decisions

    def record_decisions(self, phase: Phase, key: str) -> Outcome | None:
        """Before `key` resumes with answers: record each `spec_gap` (or `--record`) answer in the spec,
        one `record_step` run and one `Decide …` commit per question. "stopped" = a human is needed."""
        record = self.cfg.record_step
        spec = self.ctx.values.get("spec") or ""
        if record is None or not spec or not (self.worktree / spec).is_file():
            return None  # no spec to write the decision into (yet): the answer reaches the step only
        events = self.run.events.read()
        answered = _pending_answer(events, key)
        if answered is None:
            return None
        answers = answered.get("answers") or {}
        mode = self._record_mode()
        for q in _questions_for(events, answered):
            text = answers.get(q["id"])
            if not text or not (answered.get("record") or mode.get(q.get("kind", "other")) == "record_step"):
                continue
            nth = sum(1 for e in events if e["type"] == "hitl_answered" and e.get("key") == key
                      and q["id"] in (e.get("answers") or {}) and e["seq"] <= answered["seq"])
            base = f"{key}/record-{q['id']}" + (f"-{nth}" if nth > 1 else "")
            cites = {e.get("question"): e.get("cite") for e in precedent.applied_events(events, key)}
            if self._record_one(phase, record, base, q, text, cite=cites.get(q["id"])) != "done":
                return "stopped"
        return None

    def _record_one(self, phase: Phase, rstep: Step, rkey: str, question: dict, text: str,
                    cite: str | None = None) -> Outcome:
        plain = Phase(name=phase.name, agent=phase.agent, model=None, skip_if=None, steps=[])
        extra = {
            "question": " ".join(str(question.get("question", "")).split()),
            "answer": text,
            "evidence": ", ".join(question.get("evidence") or []) or "(none given)",
            "topic": question_summary(str(question.get("question", ""))),
        }
        if isinstance(cite, str) and cite:  # K5: only the checked citation, never the model's own words
            extra["evidence"] += " " + precedent.cite_tag(cite)
        step = dataclasses.replace(rstep, commit=False)
        outcome = self.run_agent_step(plain, step, rkey, extra=extra, role=rstep.role or "plan",
                                      size=False)
        if outcome != "done":
            return outcome
        if any(e["type"] == "decision_recorded" and e.get("key") == rkey for e in self.run.events.read()):
            return "done"
        since = self._since_step_started(rkey)
        start_tree = str(since[0].get("start_tree") or "") if since else ""
        paths = changed_paths(self.worktree, start_tree, snapshot(self.worktree)) if start_tree else []
        subject = fmt(rstep.message or "Decide {topic} in the {module} spec", {**self.ctx.values, **extra})
        message = f"{subject}\n\nQuestion: {extra['question']}\nAnswer: {text}"
        try:
            sha = commit(self.worktree, message, self.cfg, paths=paths, expected_head=runner_head(self.run),
                         forbid=vuln.run_forbidden(self.cfg, self.run))
        except CommitRejected as exc:
            raise_hitl(self.cfg, self.run, "guard_violation", rkey, f"Guard violation in {rkey}: {exc.kind}: {exc}")
            return "stopped"
        except NothingToCommit:
            sha = None
        self.run.emit("decision_recorded", key=rkey, sha=sha, question=extra["question"], answer=text)
        if sha:
            self.run.emit("step_committed", key=rkey, sha=sha, summary=subject)
        return "done"

    # ------------------------------------------------------------------ finish

    def run_finish(self, phase: Phase, step: Step, key: str) -> Outcome:
        """Bring the latest target branch in; refuse uncommitted changes; in a backlog run, mark the item done
        (`backlog_writes.mark_done`); push the branch (never forced) and open a draft pull request against `fork_from`,
        the branch the run was cut from; then check it merges cleanly."""
        self.run.refresh()
        if self.run.state["waiting"] is not None:
            return "stopped"
        branch = str(self.run.state.get("branch") or "")
        target = self.cfg.project.fork_from
        events = self.run.events.read()
        opened = [e for e in events if e["type"] in ("pr_opened", "pr_updated") and e.get("key") == key]
        if opened:  # this step's own pull request, opened or updated; an early one (`<phase>/early_pr`) is not it
            link(self.run, self.cfg)  # a runner stopped between `pr_opened` and its link links on resume; a no-op once linked
            if self.file_findings(key) != "done":  # what an earlier pass left owed (a retry), filed once the PR exists
                return "stopped"
            self.run.emit("step_finished", key=key, status="done", summary=f"draft pull request {opened[-1]['url']}")
            return "done"
        early = [e for e in events if e["type"] == "pr_opened" and e.get("early")]
        if branch in (self.cfg.project.base_branch, target):
            raise_hitl(self.cfg, self.run, "blocked", key,
                       f"{branch} is the base branch: finish pushes a run's own branch, never the pull request's target.")
            return "stopped"
        if step.sync is not None and self._final_fix_open(key):  # a stopped final fix resumes first: its edits are
            if self._final_fix(phase, step.sync, key, None) != "done":  # still in the work tree, uncommitted
                return "stopped"
        if not clean_tree(self.cfg, self.run, self.worktree, key, resume_merge=True):  # a half-done sync resumes
            return "stopped"
        if self.run_sync(phase, step, key) != "done":
            return "stopped"
        if not self.runner_commits_only(key):
            return "stopped"
        try:  # on top of the merge, before the audit: the gates' evidence carries across this one commit
            backlog_writes.mark_done(self.cfg, self.run, self.worktree)
        except (CommitRejected, NothingToCommit, backlog_file.EditRefused, GitError,
                subprocess.CalledProcessError) as exc:
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not mark the item done in the backlog: {exc}")
            return "stopped"
        lane = str(self.ctx.values.get("lane") or self.run.state.get("pipeline") or "")
        if (deferred_full(self.run.events.read())  # a fix step ran the affected tier: the full set is still owed,
                and not ci_stands_in(self.cfg, self.run, self.worktree, self, lane)):  # unless CI runs it on the push
            if self.final_check(phase, step, key) != "done" or not self.runner_commits_only(key):
                return "stopped"
        try:
            sha = head(self.worktree)  # what the audit checks is exactly what gets pushed
        except (GitError, subprocess.CalledProcessError) as exc:
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not read HEAD of {self.worktree}: {exc}")
            return "stopped"
        if not audit(self.cfg, self.run, self.worktree, self.ctx, key, executor=self):  # on the tree to be pushed, before the push
            return "stopped"
        if not self._unmoved(key, sha) or not clean_tree(self.cfg, self.run, self.worktree, key):
            return "stopped"
        if not self._vuln_scope(key, sha):
            return "stopped"
        body = self.write_pr_body()
        if early:  # the draft opened early: push the audited tree and bring its description up to date
            url = str(early[-1]["url"])
            try:
                push(self.worktree, branch, sha=sha)
                host = forge.for_repo(self.run.repo, self.cfg)
                host.update_pr_body(self.worktree, url, body)
                thread = host.body_thread(self.worktree, url)
            except (GitError, HostError) as exc:
                raise_hitl(self.cfg, self.run, "blocked", key, f"Could not push {branch} or update {url}: {exc}")
                return "stopped"
            self.run.emit("pr_updated", url=url, key=key, sha=sha, **({"thread": thread} if thread else {}))
        else:
            try:
                push(self.worktree, branch, sha=sha)
                host = forge.for_repo(self.run.repo, self.cfg)
                url = host.create_draft_pr(self.worktree, target, branch, self._pr_title(), body,
                                           work_item=work_item_for(self.run.state.get("params") or {}, self.cfg))
                thread = host.body_thread(self.worktree, url)
            except (GitError, HostError) as exc:
                raise_hitl(self.cfg, self.run, "blocked", key, f"Could not push {branch} or open the pull request: {exc}")
                return "stopped"
            # the pushed head `ci` watches and reviews
            self.run.emit("pr_opened", url=url, key=key, sha=sha, **({"thread": thread} if thread else {}))
        link(self.run, self.cfg)  # as soon as the PR exists, before a conflict or a CI stop can park the run
        if self.confirm_mergeable(phase, step, key, url) != "done":
            return "stopped"
        if self.file_findings(key) != "done":  # the queued findings become issues now that the PR has a URL
            return "stopped"
        self.run.emit("step_finished", key=key, status="done", summary=f"draft pull request {url}")
        return "done"

    def open_early_pr(self, phase: str) -> None:
        """Push the branch and open the draft pull request now that `phase` is approved (`ci.early_pr_after`), so CI
        runs while the later phases do. Nothing when a pull request is already open, when the run walks no `finish`
        step (its lane, or a `--to` before it), or on the base branch. It is a draft only and no evidence: `finish`
        still audits the final tree, pushes it and updates the body, and only the `ci` step marks it ready. A dirty
        tree, a commit the runner did not make, a failed push or a failed `gh pr create` is `early_pr_failed`, never
        a stop: `finish` opens the pull request the usual way."""
        self.run.refresh()
        state = self.run.state
        events = self.run.events.read()
        branch = str(state.get("branch") or "")
        if any(e["type"] == "pr_opened" for e in events) or not self._walks_finish():
            return
        if not branch or branch in (self.cfg.project.base_branch, self.cfg.project.fork_from):
            return
        key = f"{phase}/{EARLY_PR}"
        try:  # every failure is `early_pr_failed`: this must never stop or crash the run
            dirty = dirty_paths(self.worktree)
            if dirty:
                raise GitError(f"uncommitted changes in {', '.join(dirty[:5])}")
            base = str(state.get("base_sha") or "")
            foreign = foreign_commits(self.run, self.cfg, self.worktree, base) if base else ["no base commit recorded"]
            if foreign:
                raise GitError(f"the branch holds commits the runner will not push: {foreign[0]}")
            sha = head(self.worktree)
            body = self.write_pr_body(early=True)  # before the push: a body that cannot be written pushes nothing
            push(self.worktree, branch, sha=sha)
            host = forge.for_repo(self.run.repo, self.cfg)
            url = host.create_draft_pr(self.worktree, self.cfg.project.fork_from, branch, self._pr_title(), body,
                                       work_item=work_item_for(state.get("params") or {}, self.cfg))
            thread = host.body_thread(self.worktree, url)
        except Exception as exc:
            self.run.emit("early_pr_failed", phase=phase, reason=clean_fact(str(exc) or type(exc).__name__))
            return
        self.run.emit("pr_opened", url=url, key=key, early=True, **({"thread": thread} if thread else {}))
        link(self.run, self.cfg)
        if self.cfg.hosts.forge == forge.AZURE_REPOS:  # Azure builds nothing for a draft until asked (best effort)
            self.queue_early(key, url, sha)

    def _walks_finish(self) -> bool:
        """Whether this run reaches a `finish` step: its lane walks one, in a phase at or before any `--to`."""
        lane = str(self.run.state.get("pipeline") or "")
        names = list(self.cfg.phases)
        to = (self.run.state.get("options") or {}).get("to_phase")
        last = names.index(to) if to in names else len(names) - 1

        def holds(steps: list[Step]) -> bool:
            return any(step.type == "finish" or holds(step.steps) for step in for_lane(steps, lane))

        return any(holds(self.cfg.phases[name].steps) for name in names[: last + 1])

    def final_check(self, phase: Phase, step: Step, key: str) -> Outcome:
        """The full `verify` set, once, on the committed tree `finish` is about to audit and push, when some step ran
        only the affected tier (`gates.deferred_full`). A pass (or a pass reused for this tree or these inputs) is
        "done", and its results are the audit's evidence. A failure goes to a session of the `sync` step, at the
        full tier, whose gates and fix loop decide and whose work the runner commits (`<key>/final_fix`); with no
        such session to run, or once it is already done, it is the audit's `gate_failed` stop. "stopped" = a human.
        A final fix that stopped is resumed by `run_finish` before anything else (`_final_fix_open`)."""
        tree = snapshot(self.worktree)
        results = run_gates_reusing(self.cfg, self.run, key, "verify", self.worktree, self.run.gate_log_dir(key), tree)
        record_results(self.run, key, results, tree)
        if gates_ok(results):
            return "done"
        failed = [r for r in results if not (r.passed or r.skipped)]
        done = (self.run.state["steps"].get(f"{key}/{FINAL_FIX}") or {}).get("status") in DONE_STATUSES
        if step.sync is not None and step.sync.fix_loop and not done:
            return self._final_fix(phase, step.sync, key, failed)
        raise_hitl(self.cfg, self.run, "gate_failed", key,
                   f"Gates failed on the tree {key} would push: {', '.join(r.name for r in failed)}.",
                   extra=failure_report(failed))
        return "stopped"

    def _final_fix(self, phase: Phase, sync: Step, key: str, failed: list | None) -> Outcome:
        """Run `<key>/final_fix`, a session of the `sync` step that checks the `verify` set at the full tier and whose
        work the runner commits; `failed` starts it in its fix loop, None resumes it (or starts it again)."""
        fixer = dataclasses.replace(sync, gates="verify", gate_tier="full", commit=True, message=FINAL_FIX_MESSAGE)
        return self.run_agent_step(self._plain(phase), fixer, f"{key}/{FINAL_FIX}",
                                   extra={"sync_report": self._sync_report([], "")}, role=sync.role, fix_first=failed)

    def _final_fix_open(self, key: str) -> bool:
        """`<key>/final_fix` started and is not finished (a stop, an approval or a retry left it open)."""
        rec = self.run.state["steps"].get(f"{key}/{FINAL_FIX}")
        return rec is not None and rec.get("status") not in (*DONE_STATUSES, "skipped")

    def _vuln_scope(self, key: str, sha: str) -> bool:
        """In a vuln run, record which paths of the pull request's diff are outside `vuln.dependency_files`
        (`vuln_scope`, which the PR's Security advisory section names): the diff from the last target-branch tip
        merged in (`base_synced`), else the fork commit, to `sha`. Other lanes record nothing. False = stopped."""
        if self.run.state.get("pipeline") != "vuln":
            return True
        try:
            code_paths = self._vuln_code_paths(sha)  # `ci_lane` holds the one computation, which auto-merge reads too
        except (GitError, subprocess.CalledProcessError) as exc:
            raise_hitl(self.cfg, self.run, "blocked", key, f"Could not list the paths {key} would push: {exc}")
            return False
        self.run.emit("vuln_scope", key=key, sha=sha, code_paths=code_paths)
        return True

    def _unmoved(self, key: str, sha: str) -> bool:
        """HEAD is still `sha`, the commit the audit checked (a gate it ran could have committed); False = stopped."""
        try:
            now = head(self.worktree)
        except (GitError, subprocess.CalledProcessError) as exc:
            now = f"unreadable ({exc})"
        if now == sha:
            return True
        raise_hitl(self.cfg, self.run, "blocked", key,
                   f"HEAD moved from {sha[:12]} to {now[:40]} during the conformance audit; nothing was pushed.")
        return False

    def write_pr_body(self, early: bool = False) -> Path:
        """Write the body to `pr.md`; record `impact_listed` when its Cross-repository impact section lists other rows
        than the run's last `impact_listed` did. Never raises for the section: it is left out and a `graph_stale`
        says why."""
        body = self.run.dir / "pr.md"
        section = _impact_section(self.run)  # computed once: the body and the event come from the same rows
        _IMPACT_HELD[self.run.id] = section
        try:
            text = render_pr_body(self.run, plan=self.ctx.values.get("plan") or None, early=early, cfg=self.cfg)
        finally:
            _IMPACT_HELD.pop(self.run.id, None)
        body.write_text(text, encoding="utf-8")
        _record_impact(self.run, section[1])
        return body

    def runner_commits_only(self, key: str) -> bool:
        """Push only what the runner committed, each message checked again; False = stopped."""
        base = str(self.run.state.get("base_sha") or "")
        try:
            foreign = foreign_commits(self.run, self.cfg, self.worktree, base) if base else ["no base commit recorded"]
        except GitError as exc:
            foreign = [f"cannot list the commits since {base[:12]}: {exc}"]
        if foreign:
            raise_hitl(self.cfg, self.run, "guard_violation", key,
                       f"Guard violation in {key}: the branch holds commits the runner will not push.",
                       extra="### Commits\n\n" + "\n".join(f"- {line}" for line in foreign))
        return not foreign

    def _pr_title(self) -> str:
        values = self.ctx.values
        subject = values.get("module") or values.get("topic") or values.get("issue") or values.get("slug")
        return f"{self.run.state.get('pipeline')}: {subject}"


# --------------------------------------------------------------------------- event helpers


def _pending_answer(events: list[dict], key: str) -> dict | None:
    """The answers given for `key` since its last agent call, if any."""
    found = None
    for event in events:
        if event["type"] == "agent_started" and event.get("step") == key:
            found = None
        elif event["type"] == "hitl_answered" and event.get("key") == key:
            found = event
    return found


def _questions_for(events: list[dict], answered: dict) -> list[dict]:
    """The questions an answer event answers: those of the last stop or park raised on its key before it."""
    questions: list[dict] = []
    for event in events:
        if event["seq"] >= answered["seq"]:
            break
        if event["type"] in ("hitl_raised", "step_parked") and event.get("key") == answered.get("key"):
            questions = list(event.get("questions") or [])
    return questions


# --------------------------------------------------------------------------- the pull request body


def _section(title: str, lines: list[str]) -> str:
    return f"## {title}\n\n" + ("\n".join(lines) if lines else "(none)")


def _untested_paths(events: list[dict]) -> list[str]:
    """The paths of the verify step's latest `untested_paths` event (the changed files no local test covers), or none."""
    latest = [e for e in events if e.get("type") == "untested_paths" and e.get("key") == verification.VERIFY_KEY]
    paths = latest[-1].get("paths") if latest else None
    return [p for p in paths if isinstance(p, str) and p] if isinstance(paths, list) else []


def _gate_lines(state: dict) -> list[str]:
    lines = []
    for key, entries in state.get("gates", {}).items():
        last: dict[str, dict] = {}
        for entry in entries:
            last[str(entry.get("gate"))] = entry
        marks = [f"{gate} {'– skipped' if e.get('skipped') else '✓' if e.get('passed') else '✗'}"
                 for gate, e in last.items()]
        lines.append(f"- `{key}`: {', '.join(marks)}")
    return lines


def _skipped_lines(state: dict) -> list[str]:
    lines = [f"- phase `{name}`: {row.get('skip_reason') or 'skipped'}"
             for name, row in state.get("phases", {}).items() if row.get("status") == "skipped"]
    lines += [f"- `{key}`: {row.get('skip_reason') or 'skipped'}"
              for key, row in state.get("steps", {}).items() if row.get("status") == "skipped"]
    return lines


def _runner_decisions(events: list[dict]) -> list[str]:
    """Every question the runner answered with the asker's recommended option: step key, question id, option, so a
    reviewer of the pull request checks each one. The question, its id, the option and its label are model text, so
    each is one clean line (`clean_fact`): a newline cannot break the list and a bidi override cannot reorder it."""
    lines = []
    for event in events:
        if event["type"] != "hitl_answered" or event.get("by") not in (AUTO_BY, PRECEDENT_BY):
            continue
        chosen = event.get("answers") or {}
        from_precedent = set(event.get("precedents") or ()) if event.get("by") == PRECEDENT_BY else set()
        for question in _questions_for(events, event):  # a precedent's own answers are listed apart, as applied
            if question["id"] in from_precedent:
                continue
            option = chosen.get(question["id"])
            labels = [o.get("label") for o in question.get("options") or [] if o.get("key") == option]
            qid, text = clean_fact(str(question["id"])), clean_fact(str(question.get("question", "")))
            label = clean_fact(str(labels[0] if labels else option))
            lines.append(f"- `{event.get('key')}` {qid} (option {clean_fact(str(option))}): {text} → {label}")
    return lines


def _precedent_lines(events: list[dict]) -> list[str]:
    """Every answer the runner took from an accepted precedent (K5): step key, question id, option, the question and
    the option's label, and the precedent's checked source. The question and label are model text and the source
    comes from the log, so each is one clean line (`clean_fact`)."""
    lines = []
    for event in precedent.applied_events(events, ""):
        qid, option = event.get("question"), event.get("option")
        question = next((q for q in _questions_for(events, event) if q.get("id") == qid), {})
        labels = [o.get("label") for o in question.get("options") or [] if o.get("key") == option]
        text = clean_fact(str(question.get("question", "")))
        label = clean_fact(str(labels[0] if labels else option))
        source = clean_fact(precedent.cite_source(str(event.get("cite") or "")))
        lines.append(f"- `{event.get('key')}` {clean_fact(str(qid))} (option {clean_fact(str(option))}): {text} → "
                     f"{label}, from {source}")
    return lines


def _runner_settled(events: list[dict]) -> list[str]:
    return [f"- `{e.get('key')}` ({e.get('stop_kind')}): {' '.join(str(e.get('summary') or 'no summary').split())}"
            for e in events if e["type"] == "resolve_finished"]


def _sync_lines(events: list[dict]) -> list[str]:
    """What the runner brought in from the target branch: the tip, any conflicts and how they were resolved, the gates."""
    lines = []
    for e in events:
        if e["type"] != "base_synced":
            continue
        files = f"; conflicts resolved in {', '.join(f'`{p}`' for p in e['conflicts'])}" if e.get("conflicts") else ""
        gates = f"; gates: {e['gates']}" if e.get("gates") else ""
        lines.append(f"- `origin/{e.get('branch')}` at `{str(e.get('target'))[:12]}` merged as `{str(e.get('sha'))[:12]}`"
                     f"{files}{gates}")
        lines += [f"  - {' '.join(str(n).split())}" for n in e.get("notes") or []]
    return lines


def _ci_lines(events: list[dict]) -> list[str]:
    return [f"- round {e.get('round')}: {e.get('note')}" for e in events if e["type"] == "ci_round"]


def _issue_link(state: dict, run_id: str, key: str, finding: dict) -> str:
    """` ([#N](url))` for a finding filed as a GitHub issue (`residual_findings: issue`), ` (filed as [AB#N](url))` for
    one filed as an Azure Boards work item, "" for one that is not. Only a URL that is an issue's or a work item's own
    (`finding_issues.issue_url`, on the run's GitHub Enterprise host when it has one, and `WORK_ITEM_URL`) is written,
    never the text a finding, `gh` or Azure printed."""
    if not run_id:
        return ""
    filed = (state.get("finding_issues") or {}).get(finding_issues.digest(run_id, {**finding, "key": key}))
    if not isinstance(filed, dict):
        return ""
    url = str(filed.get("url") or "")
    host = state.get("ghe_host")
    match = finding_issues.issue_url(host if isinstance(host, str) and host else None).fullmatch(url)
    if match:
        return f" ([#{match.group(1)}]({url}))"
    match = finding_issues.WORK_ITEM_URL.fullmatch(url)
    return f" (filed as [AB#{match.group(1)}]({url}))" if match else ""


def _open_findings(state: dict, events: list[dict], run_id: str = "") -> list[str]:
    """What reviewers raised and nothing fixed: the last round of each review, and of each flagged step. A finding
    filed as an issue links it."""
    last: dict[str, list] = {key: list(review.get("findings") or []) for key, review in state.get("reviews", {}).items()}
    for event in events:
        if event["type"] == "step_findings":
            last[str(event.get("key"))] = list(event.get("findings") or [])
    return [f"- `{key}`: {finding_line(as_finding(f))[2:]}{_issue_link(state, run_id, key, f)}"
            for key, findings in last.items() for f in findings]


def _conformance(run: Run, events: list[dict]) -> str | None:
    """The Conformance section from the run's last audit; None when no audit ran."""
    checks = [e for e in events if e["type"] == "conformance_checked"]
    lines = render_section(checks[-1] if checks else None, run.id)
    return _section("Conformance", lines) if lines else None


IMPACT_NOTE = ("From the workspace index on the machine that ran this run; each repository as it was last indexed. "
               "Nothing was changed in those repositories.")
IMPACT_ROWS = 20  # rows shown for one repository, then "and N more"
IMPACT_NO_TREE = "links: the pull request's impact section has no work tree to read"
IMPACT_FAILED = "links: the pull request's impact section could not be built"


_IMPACT_HELD: dict[str, tuple[str | None, dict | None]] = {}  # a run's section while `write_pr_body` renders its body


def _impact_stale(run: Run, reason: str) -> None:
    """One `graph_stale` per reason in the run, as the prompts' group records it (`graph_lane.record_stale`)."""
    from agentflow import graph_lane

    graph_lane.record_stale(run, reason)


def _impact_section(run: Run) -> tuple[str | None, dict | None]:
    """The Cross-repository impact section and the `impact_listed` payload (`repos`, `rows`, `paths`, `digest`), for a
    run that pinned links; `(None, None)` for one that did not. It reads the run's own pinned links file and the paths
    changed in its work tree since its fork commit: the users of those paths in the other repositories, as last indexed,
    each with the command to run there. It names no path of this machine and runs nothing. With `workspace.graph` off
    now it is none, a consumer that is not linked now (`graph_workspace.linked_ids`) is left out, and so is an HTTP
    row whose `workspace.calls` line is gone now (`graph_workspace.allowed_calls`). Never raises:
    a section that cannot be built is none, with a `graph_stale` of a fixed reason."""
    try:
        from agentflow import graph_impact, graph_lane, graph_links, graph_pin, graph_workspace, pack

        pinned = run.state.get("graph")
        if not isinstance(pinned, dict) or not isinstance(pinned.get("links"), dict):
            return None, None  # the run pinned no links
        if not graph_workspace.enabled():  # turned off since the pin: nothing of a sibling is published
            return None, None
        path = graph_pin.links_path(run)
        if path is None:  # pinned, and gone since: the same fixed reason the prompts' group records
            _impact_stale(run, graph_lane.LINKS_MISSING)
            return None, None
        worktree, base = run.state.get("worktree"), run.state.get("base_sha")
        if not (isinstance(worktree, str) and worktree and isinstance(base, str) and base):
            _impact_stale(run, IMPACT_NO_TREE)
            return None, None
        provider = graph_workspace.member_id(pack.checkout_root(run.repo))
        try:
            held = graph_links.load(path)
        except Exception:  # the reason is fixed: an error's text may quote a sibling's value or a path
            _impact_stale(run, graph_lane.LINKS_UNREADABLE)
            return None, None
        # a consumer that stopped sharing, or left the workspace, since the pin is left out
        links = graph_links.restricted(held, graph_workspace.linked_ids() | {provider})
        links = graph_links.http_gated(links, graph_workspace.allowed_calls())  # a line removed since: no HTTP row
        paths = changed_since(Path(worktree), base)[:graph_impact.PATHS_MAX]
        result = graph_impact.impact(paths, (), links, provider, commit="", off="", rows_cap=IMPACT_ROWS,
                                     repos_cap=graph_links.MAX_REPOS)
        mine = links.repos.get(provider)
        provider_label = graph_impact.label(mine if mine is not None else graph_links.RepoRow(provider, "", "", "", ""))
        lines = [IMPACT_NOTE, ""]
        if not result.outside:
            others = len([rid for rid in links.repos if rid != provider])
            lines.append(f"No consumer in the {others} other {'repository' if others == 1 else 'repositories'} of the "
                         "workspace (as last indexed).")
        for group in result.outside:
            lines += _impact_group(group, run.id, provider_label)
        text = "\n".join(lines).rstrip("\n")
        shown = sum(len(g.rows) + g.more for g in result.outside)
        payload = {"repos": len(result.outside), "rows": shown, "paths": len(paths),
                   "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()}
        return f"## Cross-repository impact\n\n{text}", payload
    except Exception:  # the reason is fixed: an error's text may quote a sibling's value or a path
        _impact_stale(run, IMPACT_FAILED)
        return None, None


def _impact_group(group, run_id: str, provider_label: str) -> list[str]:
    """One consuming repository's block: its label, its index, its rows, and the command to run there. Everything a
    sibling wrote (the label, each row's paths, key and line) is shown in a code span or the fenced command, so
    GitHub never turns `@scope`, `owner/repo#12` or `__init__` into a mention, a backlink or emphasis. A row whose text
    holds a backtick or a line break (none passes `safe_row`) is left out and counted in "more"."""
    from agentflow import graph_impact, graph_links

    commit = group.commit if graph_links.COMMIT.fullmatch(str(group.commit)) else ""
    index = f"index at {commit[:7]}" if commit else "index commit unknown"
    lines = [f"### `{group.label}`", "", f"{index}, {graph_impact.indexed_on(group.built_at)}", ""]
    texts = [graph_impact.row_text(row) for row in group.rows]
    kept = [(row, text) for row, text in zip(group.rows, texts) if "`" not in text and "\n" not in text and "\r" not in text]
    more = group.more + len(group.rows) - len(kept)
    lines += [f"- `{text}`" for _, text in kept]
    if more:
        lines.append(f"- and {more} more")
    mine = sorted({row.consumer_path for row, _ in kept})
    theirs = sorted({row.provider_path for row, _ in kept})
    command = graph_impact.ready_command(group.label, provider_label, run_id, mine, theirs)
    return [*lines, "", "```", command, "```", ""]


def _record_impact(run: Run, payload: dict | None) -> None:
    """Record `impact_listed` for the section a body now carries (its `payload`), once per distinct digest. Never
    raises."""
    try:
        if payload is None:
            return
        last = [e for e in run.events.read() if e["type"] == "impact_listed"]
        if last and last[-1].get("digest") == payload["digest"]:
            return
        run.emit("impact_listed", **payload)
    except Exception:
        _impact_stale(run, IMPACT_FAILED)


def _security_advisory(run: Run, cfg: Config | None) -> str | None:
    """The Security advisory section of a vuln run (`vuln.pr_lines`, then `pin_lane.pr_lines`); None for a run with no
    alert. The probe and pin lines are read against the tree of the worktree's `HEAD`, and the dependency review line
    against its commit: the commit every caller of the body has just pushed or is about to push ("" when it cannot be
    read, which never shows "cleared", a checked pin or a passing review)."""
    if not (run.dir / vuln.ALERT_JSON).is_file():
        return None
    worktree = str(run.state.get("worktree") or "")
    try:
        found = worktree and Path(worktree).is_dir()
        tree, sha = (head_tree(Path(worktree)), head(Path(worktree))) if found else ("", "")
    except (GitError, subprocess.CalledProcessError, OSError):
        tree, sha = "", ""
    lines = vuln.pr_lines(run, tree, sha)
    return _section("Security advisory", lines + pin_lane.pr_lines(cfg, run, tree)) if lines else None


_WORK_ITEM = re.compile(r"[1-9][0-9]{0,9}")  # an Azure Boards work item number


def _work_item(params: dict) -> str | None:
    """The run's `params.issue` when it is a work item number, else None."""
    number = str(params.get("issue") or "")
    return number if _WORK_ITEM.fullmatch(number) else None


def issue_line(params: dict, host: Tracker, *, forge_name: str = forge.GITHUB) -> str | None:
    """The tracker's closing line (`Refs #N` for an epic, `Closes #N` for any other issue), else None. On Azure Repos
    with an Azure Boards tracker it is `AB#N` for a work item number (an epic too, and never a closing keyword), else
    None. It depends on `params`, the tracker and the forge's name, which only word the line."""
    if not params.get("issue"):
        return None
    if forge_name == forge.AZURE_REPOS and host.name == "azure_boards":
        number = _work_item(params)
        return f"AB#{number}" if number else None
    return host.closing_line(str(params["issue"]), bool(params.get("issue_epic")))


def work_item_for(params: dict, cfg: Config | None) -> str | None:
    """The work item number `create_draft_pr` links (`work_item=`): the run's `params.issue` when the tracker is Azure
    Boards and it is a work item number, else None. GitHub's forge ignores it."""
    if getattr(getattr(cfg, "hosts", None), "tracker", None) != "azure_boards":
        return None
    return _work_item(params)


def _issue_line_for(run: Run, params: dict, cfg: Config | None) -> str | None:
    """`issue_line` for the run's tracker; None when that host is off (a PR body never fails on a parked host)."""
    forge_name = getattr(getattr(cfg, "hosts", None), "forge", forge.GITHUB)
    try:
        return issue_line(params, tracker.for_repo(run.repo, cfg), forge_name=forge_name)
    except HostError:
        return None


def render_pr_body(run: Run, plan: str | None = None, *, early: bool = False, cfg: Config | None = None) -> str:
    """The draft pull request's body: plan link, spend vs budget, gate summary, the verification story, the conformance audit, skipped steps and reasons,
    effort changes with reasons, footer mismatches, refine rounds, then the attribution line. `early`: the body of a
    draft opened before `finish` (`ci.early_pr_after`), whose first line says review is still running. It writes no
    file and no event but one: for a run with pinned links, a Cross-repository impact section that cannot be built is
    left out and recorded as a `graph_stale` (once per reason); `write_pr_body` records `impact_listed`."""
    run.refresh()
    state = run.state
    branch = state.get("branch") or "?"
    plan = plan or str((state.get("params") or {}).get("plan") or "")
    spend = float(state.get("spend_usd") or 0.0)
    budget, soft = state.get("budget_usd"), state.get("soft_budget_usd")
    if budget and soft:
        spend_line = f"Spend: ${spend:.2f} of ${float(soft):.2f} soft · ${float(budget):.2f} hard budget"
    else:
        spend_line = f"Spend: ${spend:.2f}" + (f" of ${float(budget):.2f} budget" if budget else " (no budget set)")
    efforts = [f"- `{c.get('key')}`: {c.get('from')} → {c.get('to')} ({c.get('reason') or 'no reason given'})"
               for c in state.get("effort_changes", [])]
    footers = [f"- after `{m.get('phase')}`: the skill footer named `{m.get('got')}`, the route went to "
               f"`{m.get('expected')}`" for m in state.get("footer_mismatches", [])]
    events = run.events.read()
    found, story = verification.read_story(run, set(cfg.gates) if cfg is not None else None)
    proofs = [e for e in events if e.get("type") == "verify_proof"]
    rejected = [e for e in events if e["type"] == "phase_rejected"]
    refines = [f"- `{e.get('phase')}` round {e.get('round')} ({'the runner' if e.get('by') == AUTO_BY else e.get('by')}): "
               f"{' '.join(str(e.get('note', '')).split())}" for e in rejected if e.get("kind") != RECONCILE]
    reconciled = Counter(str(e.get("phase")) for e in rejected if e.get("kind") == RECONCILE)
    refines += [f"- Doubt review: {n} reconcile round(s) on {phase}" for phase, n in reconciled.items()]
    parts = [
        EARLY_LINE if early else None,
        f"Opened by agentflow run `{run.id}` ({state.get('pipeline')}) from branch `{branch}`.",
        _issue_line_for(run, state.get("params") or {}, cfg),
        _security_advisory(run, cfg),
        f"Marked done after `{marked['phase']}` by {marked['by']}: the phases under Skipped steps did not run."
        if (marked := state.get("marked_done")) else None,
        f"Plan: `{plan}`" if plan else "Plan: none",
        spend_line,
        _section("Gates", _gate_lines(state)),
        _section("Verification", verification.render_pr(found, story, verification.stale_sha(events),
                                                        _untested_paths(events), proofs[-1] if proofs else None)),
        _section("Review", review) if cfg and (review := cross_review.summary_lines(cfg, events, state["pipeline"])) else None,
        _conformance(run, events),
        (_IMPACT_HELD[run.id] if run.id in _IMPACT_HELD else _impact_section(run))[0],
        _section("Skipped steps", _skipped_lines(state)),
        _section("Effort changes", efforts),
        _section("Footer mismatches", footers),
        _section("Refine rounds", refines),
        _section("Decisions the runner took", _runner_decisions(events)),
        _section("Precedents applied", _precedent_lines(events)) if _precedent_lines(events) else None,
        _section("Stops the runner settled", _runner_settled(events)),
        _section("Merge from the target branch", _sync_lines(events)) if _sync_lines(events) else None,
        _section("CI", _ci_lines(events)),
        _section("Findings left open", _open_findings(state, events, run.id)),
        PR_FOOTER,
    ]
    return "\n\n".join(part for part in parts if part) + "\n"
