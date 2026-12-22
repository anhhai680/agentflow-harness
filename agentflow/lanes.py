"""The agent step lifecycle: run one config step through an agent until it is done or needs a human.

`Executor.run_agent_step` goes round one loop per agent call, in this order: budget check (the soft
budget notifies once, the hard one stops), then model and effort (from state; for a new step, the level a
read-only sizer session gave it (`sizing_lane.py`), else `effort.default`), prompt, tree snapshot, the call
(`agent_started` ... `agent_exited`, spend, one `permission_denied` per denial; inside an `advance` turn it holds a
machine-wide `run_cap` slot, and a pause or cancel while the cap holds it stops the step), guards, the
`result.json`, gates and doc checks (`checks:`, which always have the fix loop) with the fix loop,
rollover; and once the result is `done` and the gates pass: the progress check, the commit
(`commit: true`) and `step_finished`. Anything the runner cannot settle stops the run for a human
(`raise_hitl`) and returns "stopped". Everything needed to go on later is in the event log, so a
new `Executor` resumes the step's recorded session.

The agent's only extra directory is the run's workspace (`workspace.py`): before each call the runner
refreshes the input copies there, and after it reads the result and `progress.md` from there only. The
runner commits only on top of the last `HEAD` it recorded (`commit_checks.runner_head`).
"""

from __future__ import annotations

import dataclasses
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal, TextIO

from agentflow import backlog_file, backlog_writes, graph_lane, graph_pin, graph_store
from agentflow import brief as brief_mod
from agentflow import (cap_rules, ci_evidence, cross_review_lane, gate_registry, gate_report, overlays, pack, precedent, prompt_build, run_cap, run_env, safeio, sizing, verification, vuln,
                       pin_lane, step_state, workspace)
from agentflow.agents import (CLAUDE_MIN_VERSION, LEAN_ARGS, NO_USER_SETTINGS, Agent, AgentCall, AgentOutcome, Interruption,
                              ignored_settings, read_only_allow)
from agentflow.autonomy import AUTO_BY, PRECEDENT_BY
from agentflow.bug_eval import BugEvalLane, exhausted_kind
from agentflow.ci_lane import CILane
from agentflow.ci_queue_lane import CIQueueLane
from agentflow.commit_checks import RUNNER_COMMITS, runner_head
from agentflow.conditions import Ctx, fmt
from agentflow.config import (RUNNER_FLAGS, Config, Phase, Step, gate_timeout_s, resolve_turn_cap, session_budget)
from agentflow.feature_lane import FeatureLane
from agentflow.finding_issue_lane import FindingIssueLane
from agentflow.flow_control import (
    StepControl,
    current_refine,
    halted,
    refine_note_block,
    refine_subject,
    writes_questions,
)
from agentflow.gates import (GateResult, failure_report, gates_ok, record_results, results_table,
                             resume_report, run_doc_checks, run_gates_reusing)
from agentflow.gates import resolve as resolve_gates
from agentflow.gitops import (CommitRejected, GitError, NothingToCommit, changed_since, commit, commit_artifact,
                              commits_between, git_state_changes, head, outside_only, reconcile_baseline, shown)
from agentflow.governor_lane import GovernorLane
from agentflow.host_lane import HostLane
from agentflow.graph_lane import GraphLane
from agentflow.guards import HARDENED, Violation, changed_paths, check_step, path_matches, snapshot
from agentflow.hitl import ResultError, StepResult, clean_fact, notify_run, raise_hitl, read_result
from agentflow.precedent_lane import STOPPED as PRECEDENT_STOPPED
from agentflow.precedent_lane import PrecedentLane
from agentflow.proof_lane import ProofLane
from agentflow.route_lane import RouteLane
from agentflow.run_control import wait_for_agents
from agentflow.sizing_lane import SizingLane
from agentflow.step_state import DENIED_SHOWN, Called, Mode, StepRun, Turn
from agentflow.sync_lane import SyncLane
from agentflow.wave_lane import WaveLane
from agentflow.state import TERMINAL, Run

Outcome = Literal["done", "skipped", "stopped"]

HOLD_POLL_S = 30.0  # short sleeps against the wall clock: a machine asleep must not stretch a wait
TIMEOUT_POLL_S = 10.0  # how often a timed-out gate looks again for the other gates it waits on (`_settle_timeouts`)
HOLD_SLACK_S = 60.0  # past `resetsAt`: clock drift must not spend the first call after a limit
BACKOFF_START_S = 60.0
BACKOFF_MAX_S = 900.0

RESULT_REMINDER = ("When you finish, write your result JSON to `{result_file}` again (the runner removed the last "
                   "one), as the \"When you finish\" section of your instructions says.")
RESOLVER_FINDINGS_SHOWN = 3
RESOLVER_FINDING_MAX = 600
BRIEF_FLAGS = ("rules", "skill", "files")
BRIEF_LEAD = ("This is a fresh session: the runner could not give this step's earlier session its brief again. "
              "Continue the step from `{progress}` and `{handoff}`: read them first, check the work tree, and do not "
              "redo finished work.")
BRIEF_CARRIED = ("## The message the earlier session was about to get\n\nThe runner was about to send this to the earlier "
                 "session. Whatever it holds (answers, a note, gate output) still applies to this step: act on it.")
RESUMABLE = ("running", "waiting_human")
WAVE_TIMEOUT_MARGIN_MIN = 15  # a wave session does its members' work: this much longer than `defaults.step_timeout_min`
UNSTARTED_STEP = (None, "pending")
FOOTER = re.compile(r"^\s*Next:\s*`?([\w.:/-]+)`?\s+(?:—|–|--?)\s", re.MULTILINE)


def footer_next(text: str) -> str | None:
    """The skill named by the last `Next: <skill> — <reason>` footer line in `text`, if any."""
    found = FOOTER.findall(text or "")
    return found[-1] if found else None


# --------------------------------------------------------------------------- the run brief


def _pin(value: object) -> dict | None:
    """A recorded pin, or None (no brief, or a session from before the brief)."""
    return value if isinstance(value, dict) else None


PIN_FIELDS: dict[str, type] = {"path": str, "sha256": str, "rules": bool, "skill": bool, "files": bool, "phase": str,
                               "role": str}  # what `build_brief` pins, every one of them
PIN_OPTIONAL: dict[str, type] = {"rules_fallback": str}
PIN_SHA = re.compile(r"[0-9a-f]{64}")


def _pin_ok(pin: dict) -> bool:
    """`pin` has exactly the fields `build_brief` gives, of their types (a flag is a bool, never a truthy stand-in) and
    a full SHA-256 digest. Anything else is malformed: the session's brief is replaced, never trusted."""
    fields = {**PIN_FIELDS, **PIN_OPTIONAL}
    if not set(PIN_FIELDS) <= set(pin) <= set(fields):
        return False
    return all(type(pin[key]) is fields[key] for key in pin) and bool(PIN_SHA.fullmatch(pin["sha256"]))


def _same_flags(a: dict, b: dict) -> bool:
    return all(type(a.get(flag)) is bool and a.get(flag) is b.get(flag) for flag in BRIEF_FLAGS)


def _seconds(seconds: float) -> str:
    """A gate's timeout for a stop summary: `1.2 s`, or minutes from a minute on (`30 min`)."""
    return f"{seconds / 60:g} min" if seconds >= 60 else f"{seconds:g} s"


DENIED_TEXT_MAX = 200
READ_ONLY_DENIED = "This step runs read-only (`agents.claude.read_only_roles`): these denials are by design."
READ_ONLY_REVERT = "Revert these before the run continues: a later step commits the whole work tree."




# --------------------------------------------------------------------------- executor


class Executor(BugEvalLane, StepControl, FeatureLane, WaveLane, SyncLane, CILane, CIQueueLane, FindingIssueLane, SizingLane,
               RouteLane, GovernorLane, HostLane, GraphLane, PrecedentLane, ProofLane, cross_review_lane.CrossReviewLane, pin_lane.PinLane):
    """Runs a run's steps: `run_steps`/`run_step` (control flow, in `flow_control`), plan tasks and
    `finish` (in `feature_lane`), test expectations and fix-looping gate steps (in `bug_eval`) and the
    agent step lifecycle here. `dry_run` prints each agent's command line and calls nothing."""

    def __init__(
        self,
        cfg: Config,
        run: Run,
        agents: dict[str, Agent],
        ctx: Ctx,
        overrides: dict[str, str],
        dry_run: bool = False,
        out: TextIO = sys.stdout,
        briefs: bool = True,
    ) -> None:
        self.cfg = cfg
        self.run = run
        self.agents = agents
        if ctx.run is None:
            ctx = dataclasses.replace(ctx, run=run, values={**ctx.values, "run": run.id})
        self.ctx = ctx
        self.overrides = overrides
        self.dry_run = dry_run
        self.out = out
        self.briefs = briefs  # the retro's session gets none
        self._brief_texts: dict[str, tuple[str, dict]] = {}  # by digest: what this executor wrote, for shared sessions
        self.handled_waits: set[tuple[str, str]] = set()  # waits the plan walk settled itself (`FeatureLane.handled`)

    @property
    def worktree(self) -> Path:
        return Path(self.run.state.get("worktree") or self.ctx.repo)

    def _fenced(self, step: Step, key: str) -> bool:
        """Whether the step may change only its `output` (`_outside_output`, `commit_artifact`): a reconcile step, and
        a step with an `output` in the phase the runner walks while the approval before it waits (`speculating`)."""
        return step.reconciles or (bool(step.output) and self.speculating == key.split("/")[0])

    # -- the lifecycle

    def run_agent_step(
        self,
        phase: Phase,
        step: Step,
        key: str,
        extra: dict[str, str] | None = None,
        mode: Mode = "first",
        role: str | None = None,
        share_session_of: str | None = None,
        fix_first: list[GateResult] | None = None,
        size: bool = True,
        turn_cap: int | None = None,
    ) -> Outcome:
        """Run `step` as `key` until it is done ("done"), or a human is needed ("stopped").

        A step already done is not run again; a step skipped by its condition, or any step in a
        dry run, is "skipped". A step whose record is `running` or `waiting_human` (the runner was
        stopped, or a human answered) resumes its recorded session at its recorded effort.
        `share_session_of` names a step whose session a new step continues (at that step's effort),
        as the tasks of a small plan do.
        `fix_first` (gates that already failed, as for a gate step) starts a step that is not resuming
        in its fix loop: the first call is fix attempt 1, with the gate output.
        `turn_cap` replaces the agent's `max_turns` for every call of the step (a later doubt round's review).
        With `size` and `effort.sizing`, a step that has not started is sized first (`SizingLane.size_step`), unless
        it continues a shared session, the run is over budget, or it is a dry run. Whether sized or not, a sizer of
        the step left open by a runner that died is checked first (`SizingLane.check_open_sizers`). A review that
        sends the step back to its session (`step_reopened` for `review`, or a refine round) raises its effort once
        (`SizingLane.escalate_effort`), as its first fix attempt after a failed gate does in `_loop`. A judgement step
        never runs below `medium` (`sizing.floor`), on any path.
        """
        extra = self._step_extra(key, extra)
        self.run.refresh()
        state = self.run.state
        rec = state["steps"].get(key) or {}
        status = rec.get("status")
        if status == "skipped":
            return "skipped"
        if status in ("done", "unchanged"):
            return "done"
        if self.current_wait() is not None or halted(state["status"]):
            return "stopped"

        role = role or step.role or prompt_build.DEFAULT_ROLE
        since = self._since_step_started(key)
        started = since[0] if since else None
        # A stop for a sizer of this step that changed the repository: the step is sized again and starts fresh, even
        # when an earlier attempt (since retried) had started a session.
        tripped = not self.dry_run and self._sizer_trip(key) is not None
        resuming = status in RESUMABLE and started is not None and not tripped
        agent_name = self.pick_agent(phase, step, key, started, resuming)  # the step's own agent, or its fallback
        agent = self.agents.get(agent_name)
        if agent is None:
            raise ValueError(f"agent {agent_name!r} is not enabled; phase {phase.name!r} needs it")
        session = rec.get("session_id") if rec.get("agent") in (None, agent_name) else None  # never another agent's
        reuses_session = bool(session) and (resuming or mode == "refine")
        if reuses_session and started is not None and started.get("model"):
            model = started["model"]
            source = started.get("model_source") or "state"
        else:
            model, source = self.model_for(phase, step, role, agent_name)
        sr = StepRun(
            phase=phase, step=step, key=key, mode=mode, role=role, agent_name=agent_name, agent=agent,
            model=model, effort=rec.get("effort") or self.cfg.effort.default, extra=extra, session=session,
            agent_profile=overlays.agent_profile(self.cfg, step),
        )
        self._set_caps(sr, turn_cap)
        judgement = sizing.is_judgement(phase.name, role)
        sr.effort = sizing.floor(sr.effort, judgement, self.cfg.effort.allowed)
        # A sizer of this step changed the repository: nothing runs until it is back as the sizer found it.
        resized = False
        if tripped:
            left = self.sizer_reset_needed(key)
            if left:
                return self._fail(sr, [Violation("sizer_edit", "reset " + ", ".join(left) + " first")])
            resized = True  # cleared: the step is sized again, whatever its row says
        # A sizer of this step left open (its runner died): compared before anything runs, sized or not.
        if not self.dry_run and not self.check_open_sizers(key):
            return "stopped"

        shared = (state["steps"].get(share_session_of) or {}) if share_session_of else {}
        takes_shared = not session and status in UNSTARTED_STEP and bool(shared.get("session_id"))
        if (size and self.cfg.effort.sizing and not self.dry_run and mode == "first" and not resuming
                and (status in UNSTARTED_STEP or resized) and (not rec.get("sized") or resized)
                and not takes_shared and not sizing.is_sizer_key(key) and self._under_budget()):
            level = self.size_step(sr, [r.name for r in fix_first or []])
            if level is None:
                return "stopped"
            sr.effort = sizing.floor(level, judgement, self.cfg.effort.allowed)
        reopened = step_state.approved(since, key) if resuming else None
        if not self.dry_run and ((reopened is not None and reopened["type"] == "step_reopened"
                                  and reopened.get("reason") == "review") or (mode == "refine" and session)):
            self.escalate_effort(sr, "review")  # a review sent the step back to its session
            sr.effort = sizing.floor(sr.effort, judgement, self.cfg.effort.allowed)
        # A resumed session keeps the brief it started with (its pin in state), whatever the config says now.
        # ... and the read-only setting it started with, whatever `read_only_roles` says now.
        if resuming and session:
            self._load_pin(sr, rec, session)
            self._load_read_only(sr, rec, session)
            turn = Turn(self._continue_prompt(sr, step_state.answers(since, key), step_state.approved(since, key)), session)
        elif mode == "refine" and session:
            self._load_pin(sr, rec, session)
            self._load_read_only(sr, rec, session)
            turn = Turn(self._refine_prompt(sr), session)
        elif takes_shared:
            sr.session = shared["session_id"]
            sr.effort = sizing.floor(shared.get("effort") or sr.effort, judgement, self.cfg.effort.allowed)
            self._load_pin(sr, shared, sr.session)
            self._load_read_only(sr, shared, sr.session)
            turn = Turn(self._prompt(sr, resume=sr.session), sr.session)
        elif resuming and reopened is not None and reopened["type"] == "step_reopened":
            # A step sent back that has no session (a wave member: its work was done in the wave's session) starts
            # fresh, led by the note it was reopened with.
            turn = Turn(f"{self._continue_prompt(sr, {}, reopened, result=False)}\n\n{self._prompt(sr)}", None)
        else:
            turn = Turn(self._prompt(sr), None)
        fixing = bool(fix_first) and not resuming
        if fixing:  # a gate step's session starts from the gate output (and a refine round's note)
            refine = current_refine(self.run, phase.name)
            note = f"\n\n{refine_note_block(refine)}" if refine is not None else ""
            sr.lead_fix = (list(fix_first or []), note)
            sr.lead = f"{self._fix_lead(sr, fix_first or [], 1, excerpt=turn.resume is not None)}{note}"
            turn = dataclasses.replace(turn, prompt=f"{sr.lead}\n\n{turn.prompt}")

        if self.dry_run:
            call = self._agent_call(sr, turn, attempt=rec.get("attempts", 0) + 1)
            print(shlex.join(agent.argv(call)), file=self.out)
            return "skipped"

        # A reconcile step starts only on a tree that holds nothing but its artifact: a stray file left from an earlier
        # stop would otherwise ride along (and the step must not take it for its own work). Checked before the
        # snapshots below, which run `git add`; a resumed step is checked once its earlier agents are gone.
        if self._fenced(step, key) and not (resuming and started is not None):
            outside = self._reconcile_start(sr, fresh=True)
            if outside:
                return self._fail(sr, outside)
        if resuming and started is not None:
            committed = [e for e in since if e["type"] == "step_committed" and e.get("key") == key]
            if committed:
                last = committed[-1]
                failed = self._record_output(sr)  # a crash after `step_committed` may have left the item unrecorded
                if failed:
                    return self._fail(sr, failed)
                self.run.emit("step_finished", key=key, status="done", summary=last.get("summary", ""), sha=last["sha"])
                return "done"
            wait_for_agents(self.run, self.cfg, key, self._timeout_s())
            if self._fenced(step, key):  # after the wait: an agent left running could still change the tree until then
                outside = self._reconcile_start(sr, fresh=False)
                if outside:
                    return self._fail(sr, outside)
            baseline = self._baseline(key, since, started)
            if isinstance(baseline, list):
                return self._fail(sr, baseline)
            sr.start_head, sr.start_tree = baseline
            # a session of this step since that baseline ran read-only (one a dead runner left, too): the guard stays on
            sr.read_only_seen = sr.read_only_seen or any(
                e["type"] == "agent_started" and (e.get("step") or e.get("key")) == key and e.get("read_only") is True
                for e in since)
            if (step_state.approved(since, key) or {}).get("type") == "hitl_approved":
                sr.resume_tree = snapshot(self.worktree)
            fresh = step_state.after_approval(since, key)
            sr.fixes = step_state.count(fresh, "fix_attempt", key)
            sr.rollovers = step_state.count(fresh, "rolled_over", key)
            capped = [e for e in fresh if e["type"] == "session_capped" and e.get("key") == key]
            sr.wrap_ups = sum(1 for e in capped if e.get("wrap_up") is True)
            # A runner that died during the wrap-up turn: the resume is that turn again, with its caps and its prompt.
            last = next((e for e in reversed(fresh) if e.get("key") == key
                         and e["type"] in ("session_capped", "fix_attempt")), None)
            if (last is not None and last["type"] == "session_capped" and last.get("wrap_up") is True
                    and last.get("cap") in cap_rules.CAP_KINDS and sr.session and turn.resume == sr.session):
                turn = cap_rules.wrap_up_turn(sr, str(last["cap"]), self._result_partial(sr))
        else:
            sr.start_head = head(self.worktree)
            sr.start_tree = snapshot(self.worktree)
            if "failed" in (status, rec.get("retry_of")):  # a restart must not adopt the earlier violation
                known = runner_head(self.run)
                if known and sr.start_head != known:  # e.g. the commit an agent made: never the new baseline
                    return self._fail(sr, [Violation("agent_commit", f"HEAD is {sr.start_head[:12]}, not the "
                                                     f"{known[:12]} the runner last recorded: reset it first")])
                dirty = self._uncommitted_forbidden(sr.start_tree)
                if dirty:
                    return self._fail(sr, [Violation("forbidden_path", p) for p in dirty])
                left = self._read_only_edits_left(since, sr.start_tree)
                if left:  # a reviewer's edits still in the tree: a restart would adopt them, then a commit take them
                    return self._fail(sr, [Violation("read_only_edit", p) for p in left])
            refine = state.get("refine") or {}
            round_ = refine.get("round") if mode == "refine" and refine.get("phase") == phase.name else None
            self.run.emit(
                "step_started", key=key, phase=phase.name, agent=agent_name, model=model, model_source=source,
                effort=sr.effort, mode=mode, round=round_, start_head=sr.start_head, start_tree=sr.start_tree,
                task=self._task_payload(key),
            )
            if fixing:
                sr.fixes = 1
                self.run.emit("fix_attempt", key=key, attempt=1, gates=[r.name for r in fix_first or []])
        sr.progress_mtime = step_state.mtime(self.run.progress_path())
        return self._loop(sr, turn)

    def dry_agent_argv(self, phase: Phase, step: Step, key: str, extra: dict | None = None,
                       role: str | None = None) -> list[str]:
        """The command line a fresh first call of `step` would get, built without touching the run."""
        agent_name = self.pick_agent(phase, step, key, None, False)  # no event in a dry run
        agent = self.agents.get(agent_name)
        if agent is None:
            raise ValueError(f"agent {agent_name!r} is not enabled; phase {phase.name!r} needs it")
        role = role or step.role or prompt_build.DEFAULT_ROLE
        model, _source = self.model_for(phase, step, role, agent_name)
        effort = sizing.floor(self.cfg.effort.default, sizing.is_judgement(phase.name, role), self.cfg.effort.allowed)
        sr = StepRun(
            phase=phase, step=step, key=key, mode="first", role=role, agent_name=agent_name, agent=agent,
            model=model, effort=effort, extra=self._step_extra(key, extra), session=None,
            agent_profile=overlays.agent_profile(self.cfg, step), dry=True,
        )
        self._set_caps(sr, None)
        turn = Turn(self._prompt(sr), None)
        return agent.argv(self._agent_call(sr, turn, attempt=1))

    def _set_caps(self, sr: StepRun, turn_cap: int | None) -> None:
        """The step's per-call caps: `turn_cap` (a later doubt round's review) or the resolved turn cap, and the role's
        spend cap. An agent the config doesn't name keeps none."""
        if sr.agent_name not in self.cfg.agents:
            sr.max_turns = turn_cap
            return
        sr.max_turns = turn_cap if turn_cap is not None else resolve_turn_cap(self.cfg, sr.agent_name, sr.step, sr.role)
        sr.budget_usd = session_budget(self.cfg, sr.agent_name, sr.role)
        if sr.budget_usd and sr.step.wave_size:  # a wave session does its members' work: their caps together
            sr.budget_usd *= sr.step.wave_size

    def _under_budget(self) -> bool:
        """The run's spend is under its hard budget (the check `_loop` stops on)."""
        budget = self.run.state.get("budget_usd") or self.cfg.defaults.run_budget_usd
        return not (budget and float(self.run.state.get("spend_usd") or 0.0) >= budget)

    def _loop(self, sr: StepRun, turn: Turn) -> Outcome:
        while True:
            budget = self.run.state.get("budget_usd") or self.cfg.defaults.run_budget_usd
            spend = float(self.run.state.get("spend_usd") or 0.0)
            soft = self.run.state.get("soft_budget_usd")
            if soft and spend >= soft and not self._soft_noted(soft):
                self.run.emit("budget_soft_reached", spend_usd=spend, soft_usd=soft, hard_usd=budget)
                notify_run(self.cfg, self.run, f"spent ${spend:.2f}: past the soft budget ${soft:.2f}; it goes on and stops at ${budget:.2f}")
            if budget and spend >= budget:  # a run from before the soft budget has one budget, not a hard one
                return self._stop(sr, "budget_exceeded", f"The run has spent ${spend:.2f} of its ${budget:.2f} {'hard budget' if soft is not None else 'budget'}.")
            # The hard mark holds a Claude step's fresh session and its first call, never a resume within the step. A host switched off: wait, holding no run cap slot.
            if sr.agent_name == "claude" and (turn.resume is None or not (self.run.state["steps"].get(sr.key) or {}).get("attempts", 0)):
                if not (self.hold_for_hosts(sr.phase.name) and self.govern(sr.key, "hard", sr.phase.name)):
                    return "stopped"

            with run_cap.working(f"{sr.phase.name}/{run_cap.CAP_STEP}", stop_on_halt=True) as go_on:
                if not go_on:  # paused or cancelled while the run cap held it
                    return "stopped"
                called = self.call_or_fall_back(sr, turn)
            if isinstance(called, Turn):  # the step's own agent is not installed: it starts again on its phase's
                turn = called
                continue
            if called.brief_error is not None:  # no agent ran: the session can't have its brief, so a fresh one starts
                if (replaced := self._replace_brief(sr, turn, called.brief_error)) is None:
                    return "stopped"
                turn = replaced
                continue
            if self.run.refresh()["status"] in TERMINAL:
                return "stopped"  # cancelled while the agent ran: nothing more is called or recorded
            outcome = called.outcome  # set whenever `brief_error` is not
            if called.refused:  # the git state changed: nothing that reads the tree has run, and nothing may
                return self._fail(sr, called.refused)
            violations = check_step(self.cfg, self.worktree, sr.start_head, sr.start_tree, called.after, outcome.tool_calls, self._forbid(sr), read_only=self._guard_read_only(sr))
            violations = [*violations, *(self._outside_output(sr, missing_ok=True) if self._fenced(sr.step, sr.key) else [])]
            if violations:
                return self._fail(sr, violations)
            fell, read = self.fallback_check(sr, called)  # a step on its own agent: a call that failed runs again on its phase's
            if fell is not None:
                turn = fell
                continue
            if outcome.interruption is not None and outcome.interruption.kind == "cli_flags":
                return self._stop(sr, "blocked", self._refused_flag_summary(sr, outcome.interruption.detail))
            if outcome.resume_failed:
                if sr.mode == "refine" and turn.resume:
                    turn = self._fresh_refine(sr, turn.resume)
                    continue
                return self._stop(sr, "blocked", f"Could not resume agent session {turn.resume}.")
            if outcome.timed_out:
                return self._stop(sr, "step_timeout", f"The agent call ran past the step timeout ({self.cfg.defaults.step_timeout_min} min).")
            if outcome.stalled:
                quiet = round((outcome.idle_limit_s or 0) / 60, 1)
                self.run.emit("watchdog_fired", key=sr.key, idle_min=quiet)
                return self._stop(sr, "step_timeout", f"The agent made no progress for {quiet} min, so the runner ended the session.")
            if outcome.capped and sr.step.role == "review":  # a truncated review is never a complete one
                if outcome.interruption is not None:  # the usage window refused it: held, and its result never read
                    next_turn = self._hold(sr, turn, outcome.interruption)
                    if next_turn is None:
                        return "stopped"
                    turn = next_turn
                    continue
                self._emit_capped(sr, outcome.capped, turn, wrap_up=False)
                self._cap_stop(sr, outcome.capped, None, wrapped=False)
                return "stopped"

            result, error = read or self._read_result(sr)  # `read`: the fallback check already read it
            if result is not None and outcome.capped:  # it wrote its result before the cap: a result as any other
                self._emit_capped(sr, outcome.capped, turn, wrap_up=False)
            if result is None:
                if outcome.rolled_over and turn.wrap_up:  # no fresh session: 3 turns can't do the step in one
                    self._cap_stop(sr, turn.wrap_up, None, wrapped=True)
                    next_turn = None
                elif outcome.rolled_over:
                    next_turn = self._rollover(sr, outcome)
                elif outcome.interruption is not None:
                    next_turn = self._hold(sr, turn, outcome.interruption)
                elif outcome.capped:
                    next_turn = self._capped(sr, outcome.capped, turn)
                elif turn.wrap_up:
                    self._cap_stop(sr, turn.wrap_up, None, wrapped=True)
                    next_turn = None
                elif not sr.reminded:
                    sr.reminded = True
                    self.run.emit("result_reminded", key=sr.key, error=error)
                    next_turn = Turn(self._reminder_prompt(sr, error), sr.session)
                else:
                    self._stop(sr, "blocked", f"No valid result.json after a reminder: {error}")
                    next_turn = None
                if next_turn is None:
                    return "stopped"
                turn = next_turn
                continue
            sr.reminded = False
            sr.holds, sr.agent_failures, sr.down_since = 0, 0, None

            if turn.wrap_up and result.status != "done":  # the wrap-up did not finish the step
                self._cap_stop(sr, turn.wrap_up, result, wrapped=True)
                return "stopped"
            if result.status == "effort_change":
                turn = self._effort_change(sr, called, result)
                continue
            if result.status == "needs_human" and not writes_questions(sr.step):  # a grill's questions are its output
                # Every question set is raised: `Resolver.take_over` (the one place the runner answers) takes the
                # recommended options when it may, and a plan task's stop it cannot settle parks in the plan walk.
                shown = self.look_for_precedents("needs_human", sr.key, result.questions)
                if shown == PRECEDENT_STOPPED:  # the precedent session changed the repository: already stopped
                    return "stopped"
                raise_hitl(self.cfg, self.run, "needs_human", sr.key, result.summary, result.questions,
                           precedents=shown)
                return "stopped"
            if result.status == "blocked":
                kind = "blocked_repeat" if called.after == sr.resume_tree else "blocked"
                return self._stop(sr, kind, result.summary or "The agent reported the step as blocked.",
                                  extra=self._denied_report(sr.key, read_only=sr.read_only))
            if result.status == "unchanged":
                edited = changed_paths(self.worktree, sr.start_tree, called.after)
                if edited:  # never leave edits uncommitted and ungated under an `unchanged` label
                    shown = ", ".join(edited[:5]) + (f" and {len(edited) - 5} more" if len(edited) > 5 else "")
                    return self._stop(sr, "blocked", f"The agent answered `unchanged` but changed {shown}. "
                                      "Approve to resume the step: it must revert those edits or finish as `done`.")
                self.run.emit("step_unchanged", key=sr.key, reason=result.summary)
                return "done"

            if result.status == "done" and not sr.cite_reminded:  # K5: one reminder, then the step goes on
                missing = self._missing_citations(sr, called.after)
                if missing:
                    sr.cite_reminded = True
                    shown_needles = ", ".join(f"`{clean_fact(n)}`" for n in missing)
                    error = f"citation missing from the spec: {shown_needles}"
                    self.run.emit("result_reminded", key=sr.key, error=error)
                    turn = Turn(self._citation_prompt(sr, shown_needles), sr.session)
                    continue

            failed = self._failed_gates(sr)
            if failed is None:  # a gate timed out twice (stopped), or a human paused or ended the run while it waited
                return "stopped"
            sr.lead, sr.lead_fix = "", None  # the gate output it carried is stale now; fix prompts carry the new output
            expected = self.check_expect(sr, result, gates_failed=bool(failed))
            if expected == "stopped":
                return "stopped"
            failed = [*failed, *expected]
            if failed:
                twice = next((r.name for r in failed if r.tier == "full" and not r.skipped and not r.timed_out
                              and (g := self.cfg.gates.get(r.name)) is not None and g.affected is not None
                              and self._full_failures(sr, r.name) >= 2), None)
                if twice is not None:  # G2: at most two full runs of a gate per step, however many attempts are left
                    return self._stop(sr, exhausted_kind(sr.step), f"{twice} failed its full run twice in this step.",
                                      extra=self._gate_report(failed))
                if (sr.step.fix_loop or sr.step.checks) and sr.fixes < self.cfg.defaults.fix_attempts:
                    sr.fixes += 1
                    self.escalate_effort(sr, "gate")  # once per step; the fix resumes the session one level up
                    self._note_failed_paths(sr, failed)
                    shown = {r.name: {"count": len(sr.failed_paths[r.name]), "paths": sr.failed_paths[r.name][:gate_report.MAX_FAILED_SHOWN]}
                             for r in failed if r.name in sr.failed_paths}
                    self.run.emit("fix_attempt", key=sr.key, attempt=sr.fixes, gates=[r.name for r in failed],
                                  **({"failed_paths": shown} if shown else {}))
                    turn = Turn(self._fix_prompt(sr, failed), sr.session)
                    continue
                names = ", ".join(r.name for r in failed)
                return self._stop(
                    sr, exhausted_kind(sr.step),
                    f"Gates still failing after {sr.fixes} fix attempt(s): {names}.", extra=self._gate_report(failed),
                )
            if sr.key == verification.VERIFY_KEY and not (self.dry_run or sr.dry):
                text = self.check_proof(sr)
                if text is not None:  # one reminder: verify runs what it claimed, or moves the claim to `not_verified`
                    turn = Turn(f"{text}\n\n{self._result_partial(sr)}", sr.session)
                    continue
            return self._finish(sr, result)

    # -- one call

    def _timeout_s(self, wave: bool = False) -> int:
        """The step's wall-clock limit: `defaults.step_timeout_min`, and for a wave session (`wave`) its margin more."""
        minutes = self.cfg.defaults.step_timeout_min + (WAVE_TIMEOUT_MARGIN_MIN if wave else 0)
        return max(1, round(minutes * 60))

    def _idle_s(self, read_only: bool = False) -> tuple[float | None, float | None]:
        """The watchdog's two limits (`agents.idle_limit`): `watchdog.no_progress_min`, and while a tool call is open
        at least the longest gate timeout (`defaults.gate_timeout_min`, or a gate's own `timeout_min` when larger),
        since a gate-length command writes nothing until it returns. 0: off.
        A `read_only` session with no tool call open ends sooner, after `watchdog.read_only_idle_min` (0: no sooner);
        while one is open it keeps the same limit, since a reviewer may run a long command."""
        minutes = self.cfg.watchdog.no_progress_min
        if not minutes > 0:  # 0, and a value `validate` refuses, never arm a watchdog that fires at once
            return None, None
        idle = minutes * 60
        longest = max([self.cfg.defaults.gate_timeout_min, *(g.timeout_min or 0 for g in self.cfg.gates.values())])
        tool = max(idle, longest * 60)
        quiet = self.cfg.watchdog.read_only_idle_min
        if read_only and quiet > 0:
            return min(minutes, quiet) * 60, tool
        return idle, tool

    def _agent_call(self, sr: StepRun, turn: Turn, attempt: int) -> AgentCall:
        idle_s, tool_idle_s = self._idle_s(sr.read_only)
        max_turns, budget_usd = cap_rules.call_caps(sr, bool(turn.wrap_up))
        return AgentCall(
            prompt=turn.prompt,
            model=sr.model,
            effort=sr.effort,
            cwd=self.worktree,
            run_id=self.run.id,
            step_key=sr.key,
            result_path=self.run.agent_result_path(sr.key),
            transcript_path=self.run.transcript_path(sr.key, attempt),
            # The workspace only: never the runs root (events, state, inbox). A read-only call may write the `out/`
            # folder of every add-dir (`agents.read_only_allow`), so nothing else may ever join this list.
            add_dirs=[self.run.agent_dir],
            runs_root=self.run.dir.parent,  # denied to the agent's edits, wherever the pack puts the state dir
            timeout_s=self._timeout_s(wave=sr.step.wave_size > 0),
            resume_session=turn.resume,
            agent_profile=sr.agent_profile,
            context_window=self.context_window_for(sr.key, sr.model),
            env=self.cfg.defaults.env,
            env_base=run_env.base(self.cfg),
            forbidden_paths=[*self.cfg.guardrails.forbidden_paths, *self._forbid(sr)],
            idle_s=idle_s,
            tool_idle_s=tool_idle_s,
            usage_windows=dict(self.run.state.get("usage_window") or {}),
            # Every call of a session with a brief passes it, the resumes too (fix, reminder, continue, effort change).
            system_prompt_file=Path(str(sr.brief.get("path"))) if sr.brief is not None else None,
            carries_rules=bool(sr.brief is not None and sr.brief.get("rules") is True),
            # Every call of a session keeps the setting the session started with (`_decide_read_only`).
            read_only_role=sr.read_only,
            dispatches=sr.step.wave_size > 0,
            self_contained=self._self_contained(sr),
            max_turns=max_turns,
            budget_usd=budget_usd,
            on_reading=self._on_reading,
            deny_az=self._deny_az(),
            **self._graph_fields(),
        )

    def _graph_fields(self) -> dict:
        """The call's graph fields (`AgentCall.graph_*`): the run's snapshot file while it exists, the command pinned with
        it, and the live store's directory to deny edits to, with `graph.enabled` or a snapshot (a run resumed after the
        graph was turned off keeps the deny). Nothing with neither, so the call is what it was; a state dir that can't be
        named gives no directory (the snapshot is under the denied runs root)."""
        fields: dict = {}
        snapshot = graph_pin.snapshot_path(self.run)
        if snapshot is not None:
            pinned = self.run.state.get("graph")
            cmd = pinned.get("cmd") if isinstance(pinned, dict) else None
            fields.update(graph_snapshot=snapshot, graph_cmd=cmd if isinstance(cmd, str) and cmd else None)
        if self.cfg.graph.enabled or snapshot is not None:
            try:
                fields["graph_dir"] = graph_store.path_for(pack.state_dir(self.run.repo)).parent
            except (OSError, RuntimeError, ValueError):
                pass
        return fields

    def _deny_az(self) -> bool:
        """Whether this call also denies Claude the `az` commands that reach Azure DevOps (`AgentCall.deny_az`): the
        run's repository has an Azure DevOps connection that signs in through `az` (`token: az_cli`). Asked at every
        call, so a switch in the user file takes effect with the next one. It reads no token and runs no `az`. A user
        file that cannot be read denies (fail closed: the rules only take commands away; `connection_for` gives None
        before it reads the file for a pair that needs no Azure DevOps, so a GitHub repository's call is unchanged)."""
        from agentflow import integrations, integrations_run, layers

        try:
            conn = integrations_run.connection_for(self.run.repo, self.cfg)
        except layers.LayerError:
            return True
        return conn is not None and conn.token == integrations.AZ_CLI

    def _forbid(self, sr: StepRun) -> list[str]:
        """What this step may not change on top of `guardrails.forbidden_paths`: its own `forbid`, plus the lane's
        (`vuln.forbidden`: the scanner ignore files in a vuln run, for every agent step, `ci`'s fix session too)."""
        return [*sr.step.forbid, *vuln.forbidden(self.cfg, str(self.run.state.get("pipeline") or ""))]

    def context_window_for(self, key: str, model: str) -> int | None:
        """The window the run has seen for this step's model: by the stream's model id when the
        step's record names one, else by the configured alias (`sonnet`); None when unseen."""
        windows = self.run.state["context_windows"]
        recorded = (self.run.state["steps"].get(key) or {}).get("model")
        for name in (recorded, model):
            if name and windows.get(name):
                return int(windows[name])
        return None

    def _call(self, sr: StepRun, turn: Turn) -> Called:
        missing = self._ensure_brief(sr)  # right before the call: the file the CLI reads is the pinned text
        if missing is not None:
            return Called(None, "", brief_error=missing)
        workspace.prepare(self.run)  # fresh copies of the inputs; whatever the agent left there is replaced
        workspace.clear_result(self.run, sr.key)  # a stale result must never count
        attempt = (self.run.state["steps"].get(sr.key) or {}).get("attempts", 0) + 1
        call = self._agent_call(sr, turn, attempt)
        seen: dict[str, object] = {"model": None, "pid": None}

        def on_event(name: str, payload: dict) -> None:
            data = dict(payload)
            if name == "agent_started":
                seen["pid"] = data.get("pid")
                data.update(sizing=False, phase=sr.phase.name, role=sr.role)  # a sizer's own call says True
                data["brief"] = sr.brief  # on every call, so a shared session's later task carries the pin on
                data["read_only"] = sr.read_only  # likewise: a resume takes the session's own setting
                if turn.resume is None and sr.brief_skipped:
                    data["brief_skipped"] = sr.brief_skipped
            elif name == "agent_session":
                seen["model"] = data.get("model")
                data.update(key=sr.key, pid=seen["pid"])
            elif name == "agent_exited":
                data["key"] = sr.key
            self.run.emit(name, **data)

        if turn.resume is None:
            self._record_lessons(sr, turn)
        self._record_context(sr, turn)  # any turn: a shared session's next task starts on a resumed turn
        outcome = self._metered(lambda: sr.agent.run(call, on_event))
        self._note_ignored_settings(sr, outcome)
        sr.session = outcome.session_id or turn.resume or sr.session
        window = outcome.context_window
        if window:  # cached under the stream's model id and the alias, so the next call finds it either way
            for name in dict.fromkeys((str(seen["model"] or sr.model), sr.model)):
                if self.run.state["context_windows"].get(name) != window:
                    self.run.emit("context_window", model=name, tokens=window)
        footer = footer_next(outcome.final_text)
        if footer:
            self.run.emit("skill_footer", key=sr.key, phase=sr.phase.name, next=footer)
        for denial in outcome.permission_denials:
            by_design = {"read_only": True} if sr.read_only else {}  # `signals` leaves these out: no rule to add
            self.run.emit(
                "permission_denied", key=sr.key,
                tool=denial.get("tool_name") or denial.get("tool"),
                input=denial.get("tool_input", denial.get("input")), **by_design,
            )
        if self._fenced(sr.step, sr.key) and sr.reconcile_base is not None:  # before the snapshot: it runs `git add`
            planted = git_state_changes(self.worktree, sr.reconcile_base)
            if planted:
                return Called(outcome, sr.start_tree, planted)
        return Called(outcome, snapshot(self.worktree))

    def _note_ignored_settings(self, sr: StepRun, outcome: AgentOutcome) -> None:
        """Say once per run (`cli_setting_ignored`) when the CLI did not honour `cache_ttl` or `lean`. Only a Claude
        run call is checked; the run goes on."""
        spec = self.cfg.agents.get(sr.agent_name)
        if sr.agent_name != "claude" or spec is None:
            return
        for setting in ignored_settings(spec, outcome.usage):
            if setting not in self.run.state["cli_settings_ignored"]:
                self.run.emit("cli_setting_ignored", key=sr.key, setting=setting, agent=sr.agent_name)

    def _record_lessons(self, sr: StepRun, turn: Turn) -> None:
        """A fresh session's prompt carries the lessons: record which ones (and their digest), and which a size
        limit dropped. Only a prompt that really holds the selected text counts, so the record is what the agent saw."""
        picked = prompt_build.lessons(self.cfg, self.ctx.repo, sr.key.split("/")[0], date.today())
        if picked.dropped:
            self.run.emit("memory_truncated", key=sr.key, tier="lessons", dropped=list(picked.dropped))
        if picked.ids and picked.text.rstrip("\n") in turn.prompt:
            self.run.emit("lessons_injected", key=sr.key, ids=list(picked.ids), digest=picked.digest)

    def _read_result(self, sr: StepRun) -> tuple[StepResult | None, str]:
        """The agent's result, read from the workspace into the run directory's copy and checked there."""
        why = workspace.take_result(self.run, sr.key)
        if why:
            return None, why
        try:
            return read_result(self.run.result_path(sr.key), refine=sr.mode == "refine"), ""
        except ResultError as exc:
            return None, str(exc)

    # -- outcomes

    def _effort_change(self, sr: StepRun, called: Called, result: StepResult) -> Turn:
        """Always refuse: the runner sizes each step before it starts, so no prompt offers a change."""
        requested = str(result.effort)
        why = "the runner sizes each step before it starts"
        self.run.emit("effort_refused", key=sr.key, requested=requested, reason=why, agent_reason=result.reason)
        note = f"Your effort change to `{requested}` was refused: {why}. Carry on with the step at `{sr.effort}`."
        return Turn(f"{note}\n\n{self._result_partial(sr)}", sr.session)

    def _hold(self, sr: StepRun, turn: Turn, why: Interruption) -> Turn | None:
        """The agent cannot work for now: wait, then return the next turn, or None when the run stopped.

        A usage limit waits for its reset, with no cap, since waiting is free. An outage backs off until
        `recovery.give_up_h`, and a call that reached the model and died counts against
        `recovery.failed_attempts`, since those cost money. A call no model answered is sent again as it was."""
        now = time.time()
        if why.kind == "usage_limit":
            reason = "usage limit"
            until = max(float(why.until or 0.0) + HOLD_SLACK_S, now + BACKOFF_START_S)
        else:
            policy = self.cfg.recovery
            sr.agent_failures += why.reached_model
            sr.down_since = sr.down_since or now
            if sr.agent_failures >= policy.failed_attempts or now - sr.down_since >= policy.give_up_h * 3600:
                self._stop(sr, "agent_unavailable",
                           f"The agent could not finish a call: {sr.agent_failures} died after reaching the model, "
                           f"{(now - sr.down_since) / 60:.0f} min since the first failure. Check the transcript.")
                return None
            reason = "agent died" if why.reached_model else "outage"
            until = now + min(BACKOFF_START_S * 2 ** sr.holds, BACKOFF_MAX_S)
        self.run.emit("run_held", key=sr.key, reason=reason, limit=why.limit,
                      until=datetime.fromtimestamp(until, UTC).isoformat(timespec="seconds"))
        if not sr.holds:
            notify_run(self.cfg, self.run, f"{sr.key} is held ({reason}); it carries on by itself.")
        sr.holds += 1
        waited = self._wait_until(until)
        self.run.emit("run_hold_ended", key=sr.key)
        if not waited:
            return None
        if turn.wrap_up:  # a wrap-up turn is sent again as it was, with its caps, whether or not it reached the model
            return turn
        return Turn(self._continue_prompt(sr, {}), sr.session) if why.reached_model else turn

    def _wait_until(self, until: float) -> bool:
        """Sleep until `until` (epoch seconds); False as soon as a human paused or ended the run."""
        while time.time() < until:
            if halted(self.run.refresh()["status"]):
                return False
            time.sleep(min(HOLD_POLL_S, max(0.0, until - time.time())))
        return not halted(self.run.refresh()["status"])

    def _rollover(self, sr: StepRun, outcome: AgentOutcome) -> Turn | None:
        """The session crossed `rollover_pct`: continue in a fresh one, or stop past `max_rollovers`. (`_loop` stops a
        wrap-up turn's rollover as the cap's kind before this: 3 turns can't do the step in a fresh session.)"""
        self.run.emit("rolled_over", key=sr.key, session_id=outcome.session_id, context_pct=outcome.context_pct)
        sr.rollovers += 1
        if sr.step.wave_size:  # its members run alone from the stop on (the wave is dissolved)
            self._stop(sr, "max_rollovers", "A wave session never rolls over: its members run alone.")
            return None
        limit = self.cfg.context.max_rollovers
        if sr.rollovers > limit:
            self._stop(sr, "max_rollovers",
                       f"The step ran out of context {sr.rollovers} times (limit {limit}); split it into smaller steps.")
            return None
        self._fresh_session(sr)
        values = self._values(sr)
        lead = (
            f"This is a fresh session: the previous one for this step ran out of context. "
            f"Continue the step from `{values['progress']}` and `{values['handoff']}`: read them first, "
            "check the work tree, and do not redo finished work."
        )
        return Turn(f"{lead}\n\n{self._prompt(sr)}", None)

    def _fresh_refine(self, sr: StepRun, gone: str) -> Turn:
        """A refine round could not resume the step's session (expired, rolled over): a fresh session gets
        the same prompt plus `progress.md` and `handoff.md`, at the same effort."""
        self.run.emit("resume_failed", key=sr.key, session_id=gone, effort=sr.effort)
        self._fresh_session(sr)
        values = self._values(sr)
        lead = (
            f"This is a fresh session: the runner could not resume this step's earlier session. "
            f"Read `{values['progress']}` and `{values['handoff']}` first: they say what the step did before. "
            "Then check the work tree and refine the step's existing output; do not start over."
        )
        return Turn(f"{lead}\n\n{self._prompt(sr)}", None)

    def _failed_gates(self, sr: StepRun) -> list[GateResult] | None:
        """The step's gates, then its doc checks (`checks:`, on the diff since the step started); the failed ones.
        None when the step stopped or the run was halted while a timed-out gate waited (`_settle_timeouts`).

        A gate that already passed in this run on the tree the step has now, with the same command, is not run
        again (`run_gates_reusing`): that covers a `gates_first` step whose session changed nothing, and a step that
        changed nothing after another step gated the same tree. In a fix attempt, the gates the last attempt named
        run first; while one of them still fails, the rest wait for the next attempt (they still run, on the final
        tree, before the step can finish)."""
        results: list[GateResult] = []
        tree = snapshot(self.worktree)
        if sr.step.gates:
            names = [g.name for g in resolve_gates(self.cfg, sr.step.gates)]
            first = [n for n in dict.fromkeys(self._last_fix_gates(sr)) if n in names] if sr.fixes else []
            log_dir = self.run.gate_log_dir(sr.key)
            tiered = self._gate_tier(sr, tree)
            self._note_untested(sr)

            def run_set(which: list[str]) -> list[GateResult] | None:
                got = run_gates_reusing(self.cfg, self.run, sr.key, which, self.worktree, log_dir, tree, **tiered)
                record_results(self.run, sr.key, got, tree, with_tail=True)
                return self._settle_timeouts(sr, got, tree)

            if first:
                affected_failed = self._failed_first(sr, first, tree)
                if affected_failed:  # the failed tests still fail: another fix attempt, with no full run in between
                    return affected_failed
                settled = run_set(first)
                if settled is None:
                    return None
                results = settled
                if gates_ok(results):
                    rest = [n for n in names if n not in first]
                    more = run_set(rest) if rest else []
                    if more is None:
                        return None
                    results += more
                else:
                    self.run.emit("gates_deferred", key=sr.key, tree=tree, gates=[n for n in names if n not in first])
            else:
                settled = run_set(names)
                if settled is None:
                    return None
                results = settled
        if sr.step.checks:
            docs = self.cfg.project.docs
            checks = run_doc_checks(sr.step.checks, self.worktree, sr.start_head, docs["idea"], docs["decisions"])
            record_results(self.run, sr.key, checks, tree, with_tail=True)
            results += checks
        return [] if gates_ok(results) else [r for r in results if not (r.passed or r.skipped)]

    def _settle_timeouts(self, sr: StepRun, results: list[GateResult], tree: str) -> list[GateResult] | None:
        """A gate that timed out is no fault of the code the session wrote, so it costs no fix attempt: the runner
        waits (up to the longest timeout among the timed-out gates) for the full-tier gates other runs had running
        when it timed out (`gate_registry`), then runs just the timed-out gates once more.

        Returns `results` with each timed-out gate replaced by its retry's result (a retry that fails is an
        ordinary failure). None when the step stopped as `gate_timeout` (a retry timed out too) or a human paused
        or ended the run during the wait. Every result is recorded: the first ones by the caller, the retry here."""
        timed = [r for r in results if r.timed_out]
        if not timed:
            return results
        names = [r.name for r in timed]
        max_wait_s = max(gate_timeout_s(self.cfg, g) for g in resolve_gates(self.cfg, names))
        others = gate_registry.running(exclude_run=self.run.id)
        self.run.emit("gate_timeout_wait", key=sr.key, gates=names, max_wait_s=max_wait_s,
                      waited_on=[f"{e.repo}/{e.run}/{e.gate}" for e in others])
        deadline = time.monotonic() + max_wait_s
        pending = set(others)
        while pending:
            if halted(self.run.refresh()["status"]):
                return None
            left = deadline - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(TIMEOUT_POLL_S, left))
            pending &= set(gate_registry.running(exclude_run=self.run.id))
        if halted(self.run.refresh()["status"]):
            return None
        retry = run_gates_reusing(self.cfg, self.run, sr.key, names, self.worktree, self.run.gate_log_dir(sr.key), tree,
                                  **self._gate_tier(sr, tree))
        record_results(self.run, sr.key, retry, tree, with_tail=True)
        again = [r for r in retry if r.timed_out]
        if again:
            limits = {g.name: gate_timeout_s(self.cfg, g) for g in resolve_gates(self.cfg, [r.name for r in again])}
            what = ", ".join(f"`{r.name}` (timeout {_seconds(limits[r.name])})" for r in again)
            waited = (f"; it waited on {', '.join(f'{e.repo}/{e.run}/{e.gate}' for e in others)}"
                      if others else "; no other gate was running")
            self._stop(sr, "gate_timeout",
                       f"Gate timed out twice, once more after waiting for the other gates: {what}{waited}. "
                       "Raise the gate's `timeout_min`, or look at why it is slow.", extra=self._gate_report(again))
            return None
        by_name = {r.name: r for r in retry}
        return [by_name.get(r.name, r) if r.timed_out else r for r in results]

    def _gate_tier(self, sr: StepRun, tree: str) -> dict:
        """`run_gates_reusing`'s `tier` and `changed` for the step: at `gate_tier: affected`, the paths that differ
        between the commit the step started on and `tree`. A step with no start commit runs the full tier.

        With `verify.evidence: ci`, the verify step runs at the affected tier too: its paths are everything the run
        changed since its fork commit, plus the test files its pinned snapshot says import them. A gate with no
        `affected` command still runs in full (`gates.run_gates`), and a run whose changes cannot be read runs the full tier.

        A `ci` step's fix session under that evidence names its own paths (`extra["ci_fix_paths"]`, one per line): the
        run's changes and the files the failed check's log names, so its gates run at the affected tier too."""
        fix_paths = [p for p in sr.extra.get("ci_fix_paths", "").split("\n") if p]
        if fix_paths:
            return {"tier": "affected", "changed": fix_paths}
        ci_tier = self._ci_tier(sr.step, sr.key)
        if ci_tier is not None:
            return ci_tier
        if sr.step.gate_tier != "affected" or not sr.start_head:
            return {"tier": "full", "changed": ()}
        return {"tier": "affected", "changed": changed_paths(self.worktree, sr.start_head, tree)}

    def _ci_verifies(self, key: str) -> bool:
        """Whether `key` is the verify step of a run whose evidence is CI's."""
        return self.cfg.verify.evidence == "ci" and key == verification.VERIFY_KEY

    def _ci_scope(self, step: Step) -> tuple[list[str], list[str]] | None:
        """For the verify step with CI as the evidence: the paths its affected tier runs over (the changes since the
        fork commit, then the test files that import them) and the changed paths no test file was found for and no
        verify gate's `affected.paths` matches. None when the fork commit or the changes cannot be read."""
        base = self.run.state.get("base_sha")
        if not isinstance(base, str) or not base:
            return None
        try:
            changed = changed_since(self.worktree, base)
        except GitError:
            return None
        patterns = [p for g in resolve_gates(self.cfg, step.gates) if g.affected is not None for p in g.affected.paths]
        edges = self._test_edges(changed, patterns)  # type: ignore[attr-defined]
        mapped = {dst for _, dst in edges}
        left = ci_evidence.untested([p for p in changed if p not in mapped], patterns) if patterns else []
        return [*changed, *dict.fromkeys(src for src, _ in edges)], left

    def _note_untested(self, sr: StepRun) -> None:
        """Record `untested_paths` once for a verify gate set that ran on CI's evidence, when it has paths."""
        scope = self._ci_scope(sr.step) if self._ci_verifies(sr.key) else None
        if scope and scope[1]:
            self.run.emit("untested_paths", key=sr.key, paths=scope[1])

    def _last_fix_gates(self, sr: StepRun) -> list[str]:
        """The gates the step's latest `fix_attempt` named: the ones its fix was for."""
        attempts = [e for e in self.run.events.read() if e["type"] == "fix_attempt" and e.get("key") == sr.key]
        return [str(name) for name in (attempts[-1].get("gates") or [])] if attempts else []

    # -- G2: a fix round starts with the failed tests, and a step runs a gate's full set at most twice

    def _full_failures(self, sr: StepRun, gate: str) -> int:
        """How many full-tier runs of `gate` failed (not skipped, not timed out) at `sr.key` since the step's latest
        `step_started` or approval (an approved stop starts the step's budget again, as it does `fix_attempts`).
        Read from the events, so the count survives a restart."""
        events = self.run.events.read()
        started = max((e["seq"] for e in events if e["type"] in ("step_started", "hitl_approved")
                       and e.get("key") == sr.key), default=0)
        return sum(1 for e in events if e["type"] == "gate_result" and e.get("key") == sr.key and e["seq"] > started
                   and e.get("gate") == gate and e.get("tier", "full") == "full" and not e.get("passed")
                   and not e.get("skipped") and not e.get("timed_out"))

    def _note_failed_paths(self, sr: StepRun, failed: list[GateResult]) -> None:
        """Fill `sr.failed_paths` for each failed full-tier result of a gate that has an `affected` command: the
        files its report (else its output tail) names (`gate_report.failed_paths`). `[]` when none is named."""
        runs = [(r, g.affected.paths) for r in failed if r.tier == "full" and not r.skipped and not r.timed_out
                and (g := self.cfg.gates.get(r.name)) is not None and g.affected is not None]
        if not runs:
            return
        tracked = self._tracked_paths()
        for r, patterns in runs:
            sr.failed_paths[r.name] = gate_report.failed_paths(r.report, r.raw_tail, tracked, patterns)

    def _tracked_paths(self) -> set[str]:
        """The files of the work tree as it is now (a snapshot, so a file the session added counts), or none."""
        tree = snapshot(self.worktree)
        proc = subprocess.run(["git", *HARDENED, "ls-tree", "-r", "-z", "--name-only", tree], cwd=self.worktree,
                              capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", check=False)
        return {p for p in proc.stdout.split("\0") if p} if proc.returncode == 0 else set()

    def _failed_first(self, sr: StepRun, names: list[str], tree: str) -> list[GateResult] | None:
        """The affected-tier round of a fix attempt: each of `names` (the gates the last fix was for) that has an
        `affected` command and failed files on record runs on those files plus what changed since its latest full
        failure, one gate at a time. Returns the results that failed, or None when nothing ran or all passed (the
        full set follows then: an affected pass is never evidence). A timed-out result is no G2 failure: it is
        dropped, and the full run that follows deals with the timeout (`_settle_timeouts`)."""
        events = self.run.events.read()
        last = next((e for e in reversed(events) if e["type"] == "fix_attempt" and e.get("key") == sr.key), None)
        recorded = (last or {}).get("failed_paths") or {}
        failed: list[GateResult] = []
        for name in names:
            gate = self.cfg.gates.get(name)
            if gate is None or gate.affected is None:
                continue
            paths = list(sr.failed_paths.get(name) or (recorded.get(name) or {}).get("paths") or [])
            if not paths:
                continue
            base = next((e.get("tree") for e in reversed(events) if e["type"] == "gate_result" and e.get("key") == sr.key
                         and e.get("gate") == name and e.get("tier", "full") == "full" and not e.get("passed")
                         and not e.get("skipped") and not e.get("timed_out") and e.get("tree")), None)
            try:
                since = changed_paths(self.worktree, str(base), tree) if base else []
            except (subprocess.CalledProcessError, OSError):
                since = []
            got = run_gates_reusing(self.cfg, self.run, sr.key, [name], self.worktree, self.run.gate_log_dir(sr.key),
                                    tree, tier="affected", changed=[*dict.fromkeys([*paths, *since])])
            record_results(self.run, sr.key, got, tree, with_tail=True)
            failed += [r for r in got if not (r.passed or r.skipped or r.timed_out)]
        return failed or None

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
                return self._fail(sr, [Violation(exc.kind, str(exc))])
            except NothingToCommit:
                sha = None
            if sha:
                self.run.emit("step_committed", key=sr.key, sha=sha, summary=result.summary)
                failed = self._record_output(sr)
                if failed:
                    return self._fail(sr, failed)
        extra = {"tree": tree} if tree else {}
        self._remember_code_map(sr, result)
        self._remember_lessons_cited(sr, result)
        self.run.emit("step_finished", key=sr.key, status="done", summary=result.summary, sha=sha, **extra)
        return "done"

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

    def _soft_noted(self, soft: float) -> bool:
        """The run already said it passed this soft budget: a soft limit notifies once per value, and plan sizing
        raising it is a new value."""
        return any(e["type"] == "budget_soft_reached" and e.get("soft_usd") == soft for e in self.run.events.read())

    @staticmethod
    def _refused_flag_summary(sr: StepRun, flag: str | None) -> str:
        """The CLI refused a flag before the session started: name it and the way out. No retry fixes it. A flag the
        runner passes means a CLI too old for it, so the key that drops it comes first and the other key second (the
        same CLI refuses that one next); any other flag came from the pack's own args."""
        prefix = f"agents.{sr.agent_name}"
        start = f"The `{sr.agent_name}` CLI refused the flag `{flag}` before the session started"
        user_settings = f"`{prefix}.user_settings: true` (the pack or your user file) drops `{NO_USER_SETTINGS[0]}`"
        lean = f"`{prefix}.lean: false` drops {' and '.join(f'`{arg}`' for arg in LEAN_ARGS)}"
        if flag in LEAN_ARGS:
            first, second = lean, user_settings
        elif flag == NO_USER_SETTINGS[0]:
            first, second = user_settings, lean
        elif flag in ("--max-turns", "--max-budget-usd"):  # a cap: its own key turns it off, role by role
            also = (f", and drop `{prefix}.max_turns` and any step's `max_turns`" if flag == "--max-turns" else "")
            return (f"{start}: run sessions need Claude Code {CLAUDE_MIN_VERSION} or later. Update the CLI, or turn the "
                    f"flag off: set each role's value in `{RUNNER_FLAGS[flag]}` to `0`{also}.")
        else:
            return (f"{start}, and the runner doesn't pass it on its own: check `{prefix}.base_args` and "
                    f"`{prefix}.effort_arg` for it, and whether this version of the CLI takes it.")
        return (f"{start}: run sessions need Claude Code {CLAUDE_MIN_VERSION} or later. Update the CLI, or turn the "
                f"flag off: {first}, and {second}.")

    def _stop(self, sr: StepRun, kind: str, summary: str, extra: str = "") -> Outcome:
        raise_hitl(self.cfg, self.run, kind, sr.key, summary, extra=extra)
        return "stopped"

    # -- caps

    def _emit_capped(self, sr: StepRun, cap: str, turn: Turn, wrap_up: bool) -> None:
        """`session_capped`: the call hit `cap`; `wrap_up` says a wrap-up turn follows (the count `run_agent_step`
        reads back after a restart)."""
        self.run.emit("session_capped", key=sr.key, cap=cap, session_id=sr.session,
                      limit=cap_rules.cap_value(self.cfg, sr, cap, bool(turn.wrap_up)), wrap_up=wrap_up)

    def _capped(self, sr: StepRun, cap: str, turn: Turn) -> Turn | None:
        """An editing step's call hit `cap` with no valid result: its one wrap-up turn, or a stop as the cap's kind
        when that turn is used (this is it, or one ran since the last approval or reopen)."""
        if turn.wrap_up or sr.wrap_ups >= 1:
            self._emit_capped(sr, cap, turn, wrap_up=False)
            self._cap_stop(sr, cap, None, wrapped=bool(turn.wrap_up))
            return None
        sr.wrap_ups += 1
        self._emit_capped(sr, cap, turn, wrap_up=True)
        return cap_rules.wrap_up_turn(sr, cap, self._result_partial(sr))

    def _cap_stop(self, sr: StepRun, cap: str, result: StepResult | None, wrapped: bool, how: str | None = None) -> None:
        """Stop as `turn_cap` or `budget_cap`, with the text `cap_rules.stop_text` builds."""
        summary, extra = cap_rules.stop_text(self.cfg, sr, cap, result, wrapped, how)
        self._stop(sr, cap_rules.CAP_KINDS[cap], summary, extra=extra)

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
        self.run.emit("guard_tripped", key=sr.key, violations=[{"kind": v.kind, "detail": v.detail} for v in violations])
        raise_hitl(self.cfg, self.run, "guard_violation", sr.key, summary)
        self.run.emit("step_finished", key=sr.key, status="failed", summary=summary)
        return "stopped"

    # -- prompt pieces

    def _rec(self, sr: StepRun) -> dict:
        return {**(self.run.state["steps"].get(sr.key) or {}), "agent": sr.agent_name, "role": sr.role}

    def _step_extra(self, key: str, extra: dict | None) -> dict:
        """`extra` plus the result path, written out because a headless agent cannot read its environment."""
        return {**(extra or {}), "result_file": str(self.run.agent_result_path(key)), "phase": key.split("/")[0]}

    def _values(self, sr: StepRun) -> dict[str, str]:
        return prompt_build.step_values(self.cfg, sr.step, self.ctx, sr.extra)

    def _prompt(self, sr: StepRun, resume: str | None = None) -> str:
        """The step's prompt for a turn that resumes session `resume`, or for a fresh session when it is None.

        A fresh session (the first turn, a rollover, a refine round whose session is gone)
        holds nothing yet, so it is never built as a continuation: the skill's text goes in again."""
        step = sr.step if resume else dataclasses.replace(sr.step, continuation=False)
        if resume is None:  # decided before the prompt is built: the prompt leaves out what the brief holds
            self._decide_read_only(sr)
            self._decide_brief(sr)
            self._set_read_only_note(sr)
            if not (self.dry_run or sr.dry):
                self.set_features(sr)
        # The one builder of a step's whole prompt: a fix, continue, reminder or refine turn never gets a new pack.
        sr.context_pack = (self.context_for(sr) if not (self.dry_run or sr.dry) and sr.role != "mechanical"
                           and graph_lane.takes_context(self.cfg, sr.step, sr.key, sr.mode) else None)
        prompt = prompt_build.build_prompt(self.cfg, step, self.ctx, self._rec(sr), sr.extra, sr.mode, brief=sr.brief,
                              self_contained=self._self_contained(sr),
                              context=sr.context_pack.text if sr.context_pack else "")
        return f"{sr.lead}\n\n{prompt}" if sr.lead else prompt

    # -- read-only roles (`agents.<name>.read_only_roles`)

    def _decide_read_only(self, sr: StepRun) -> None:
        """A fresh session's read-only setting (`sr.read_only`): its role is one of the agent's `read_only_roles`, the
        agent takes the setting, and the allow rule can name the workspace exactly. A workspace path it can't name runs
        the step as before, never read-only, and says so once per run (`read_only_skipped`); a dry run says nothing."""
        sr.read_only = False
        spec = self.cfg.agents.get(sr.agent_name)
        if spec is None or sr.role not in spec.read_only_roles or not getattr(sr.agent, "takes_read_only_role", False):
            return
        try:
            read_only_allow([self.run.agent_dir])  # the rules `agents.argv` builds: it raises the same way
        except ValueError as exc:
            if not (self.dry_run or sr.dry) and not any(
                    e["type"] == "read_only_skipped" for e in self.run.events.read()):
                self.run.emit("read_only_skipped", key=sr.key, reason=str(exc))
            return
        sr.read_only = sr.read_only_seen = True

    def _set_read_only_note(self, sr: StepRun) -> None:
        """A fresh read-only session's `{read_only_note}`: the note (its `{progress}` filled in here, because a value's
        own placeholders are never filled) and the table of the run's gate results to date when it has any. Any other
        fresh session, or a resumed turn, has none: a resumed session was told at its start."""
        extra = {k: v for k, v in sr.extra.items() if k != "read_only_note"}
        if sr.read_only:
            note = fmt(getattr(sr.agent, "read_only_note", None) or prompt_build.READ_ONLY_NOTE, {"progress": self._values(sr)["progress"]})
            table = results_table(self.run.events.read())
            extra["read_only_note"] = f"{note}\n\n{table}" if table else note
        sr.extra = extra

    def _load_read_only(self, sr: StepRun, row: dict, session: str) -> None:
        """A resumed session's read-only setting, from its step row (`agent_started.read_only`), whatever the config
        says now. A session from before the setting, or a row whose setting belongs to another session, is False."""
        sr.read_only = row.get("read_only") is True and row.get("read_only_session") == session
        sr.read_only_seen = sr.read_only_seen or sr.read_only

    def _guard_read_only(self, sr: StepRun) -> bool:
        """The tree guard's `read_only` (`check_step`): this session is read-only, or an earlier session of the step
        since its baseline was (`read_only_seen`), whatever a fresh session decided since. The argv and the prompt
        follow `sr.read_only` alone."""
        return sr.read_only or sr.read_only_seen

    def _self_contained(self, sr: StepRun) -> bool:
        """The call gets no skills listing (`--disable-slash-commands`), so its prompt names skill files, not skills: a
        read-only session, a reconcile step and the record step."""
        record = self.cfg.record_step
        return sr.read_only or sr.step.reconciles or (record is not None and sr.step.id == record.id)

    def _read_only_edits_left(self, since: list[dict], tree: str) -> list[str]:
        """The paths the step's last `read_only_edit` violation named that `tree` still has changed against the start
        of that failed session (its `step_started`, the first of `since`). A restart must not adopt them."""
        if not since or not since[0].get("start_tree"):
            return []
        named: list[str] = []
        for event in since:
            if event["type"] == "guard_tripped":
                found = [str(v.get("detail")) for v in event.get("violations") or []
                         if isinstance(v, dict) and v.get("kind") == "read_only_edit"]
                named = found or named
        if not named:
            return []
        try:
            still = set(changed_paths(self.worktree, str(since[0]["start_tree"]), tree))
        except (subprocess.CalledProcessError, OSError):  # the start tree can't be read: every named path counts
            return named
        return [path for path in named if path in still]

    # -- the run brief

    def _decide_brief(self, sr: StepRun) -> None:
        """A fresh session's brief: built and written (`sr.brief`, `sr.brief_text`) when this executor gives briefs,
        `context.run_brief` is on and the agent takes one; a brief that can't be built or written gives none, and
        the reason goes on the call's `agent_started` (`sr.brief_skipped`). A dry run builds it and writes nothing."""
        sr.brief = sr.brief_text = sr.brief_skipped = sr.brief_invalid = None
        if not (self.briefs and self.cfg.context.run_brief and getattr(sr.agent, "takes_brief", False)):
            return
        if sr.brief_refused:
            sr.brief_skipped = sr.brief_refused
            return
        built = self._build_brief(sr, sr.phase.name, sr.role)
        if isinstance(built, str):
            sr.brief_skipped = built
            return
        text, pin = built
        if not (self.dry_run or sr.dry):
            why = self._write_brief(pin, text)
            if why:
                sr.brief_skipped = why
                return
        sr.brief, sr.brief_text = pin, text
        self._brief_texts[pin["sha256"]] = (text, pin)

    def _build_brief(self, sr: StepRun, phase_name: str, role: str) -> tuple[str, dict] | str:
        try:
            body = prompt_build.template(self.cfg, sr.step.prompt or prompt_build.DEFAULT_TEMPLATE).strip()
        except (OSError, UnicodeError) as exc:
            return f"the step's template could not be read: {exc}"[:prompt_build.BRIEF_REASON_MAX]
        return prompt_build.build_brief(self.cfg, self.run, phase_name, sr.step, role, body, self._values(sr))

    def _write_brief(self, pin: dict, text: str) -> str | None:
        """Write the brief file afresh (whatever is at its path is replaced, never followed); why it failed, or None."""
        try:
            safeio.ensure_dir(self.run.dir / prompt_build.BRIEF_DIR)
            safeio.replace_file(Path(str(pin["path"])), text.encode("utf-8"))
        except OSError as exc:
            return f"the brief file could not be written: {exc}"[:prompt_build.BRIEF_REASON_MAX]
        return None

    def _load_pin(self, sr: StepRun, row: dict, session: str) -> None:
        """A resumed session's pin, from its step row in state; its text when this executor wrote it, else rebuilt
        before the call. A pin that is malformed (`_pin_ok`) or bound to another session than `session` (the row's
        `brief_session`) is refused at the call (`sr.brief_invalid`), which then starts a fresh session."""
        sr.brief = _pin(row.get("brief"))
        sr.brief_invalid = None
        if sr.brief is not None and not _pin_ok(sr.brief):
            sr.brief_invalid = "the pinned brief is malformed"
        elif sr.brief is not None and row.get("brief_session") != session:
            sr.brief_invalid = "the pinned brief belongs to another session"
        cached = self._brief_texts.get(str(sr.brief.get("sha256"))) if sr.brief is not None else None
        sr.brief_text = cached[0] if cached is not None and _same_flags(cached[1], sr.brief) else None

    def _ensure_brief(self, sr: StepRun) -> str | None:
        """Before every call of a session with a pin: the pinned file holds exactly the pinned text. The text is the
        one kept in memory, or after a restart `build_brief` run again for the pinned phase and role; it must have the
        pinned digest and flags, and the pinned path must be this run's brief file named by that digest. Why the call
        can't have it, or None."""
        pin = sr.brief
        if pin is None:
            return None
        if sr.brief_invalid is not None:
            return sr.brief_invalid
        try:
            phase, role, sha = str(pin["phase"]), str(pin["role"]), str(pin["sha256"])
            path = Path(str(pin["path"]))
        except (KeyError, TypeError, ValueError):
            return "the pinned brief is malformed"
        text = sr.brief_text
        if text is None:
            built = self._build_brief(sr, phase, role)
            if isinstance(built, str):
                return f"the brief could not be rebuilt: {built}"[:prompt_build.BRIEF_REASON_MAX]
            text, rebuilt = built
            if not _same_flags(rebuilt, pin):
                return "the rebuilt brief does not hold what its pin says"
        if brief_mod.digest(text) != sha:
            return "the brief does not match its pinned digest"
        if path != self.run.dir / prompt_build.BRIEF_DIR / brief_mod.file_name(phase, role, text):
            return "the pinned path is not this run's brief file"
        why = self._write_brief(pin, text)
        if why:
            return why
        sr.brief_text = text
        self._brief_texts[sha] = (text, pin)
        return None

    def _replace_brief(self, sr: StepRun, turn: Turn, why: str) -> Turn | None:
        """The session's brief can't be given to its next call (a template changed between a shared session's tasks,
        an engine upgrade, a tampered file): a fresh session, which records a new pin, as `_rollover` does. A fresh
        session whose own brief failed this way goes on without one, so this never loops. A resumed turn's own message
        (a human's or the runner's answers, an approval or reopen note, a fix turn's gate output) goes after the fresh
        prompt, under `BRIEF_CARRIED`, so nothing it said is lost; a fresh turn's prompt is built again whole. During a
        wrap-up turn it stops as the cap's kind instead (None), as a wrap-up turn's rollover does (`_loop`)."""
        if turn.wrap_up:  # recorded, but nothing is replaced: no fresh session starts
            self.run.emit("brief_replaced", key=sr.key, reason=why, session_id=turn.resume, wrap_up=True)
            self._cap_stop(sr, turn.wrap_up, None, wrapped=True,
                           how=f"the session's brief could not be given again: {why}")
            return None
        self.run.emit("brief_replaced", key=sr.key, reason=why, session_id=turn.resume)
        if turn.resume is None:
            sr.brief_refused = why
        old_lead = self._fresh_session(sr)
        values = self._values(sr)
        lead = BRIEF_LEAD.format(progress=values["progress"], handoff=values["handoff"])
        prompt = f"{lead}\n\n{self._prompt(sr)}"
        if turn.resume is not None:
            carried = turn.prompt.strip()
            if old_lead and carried.startswith(old_lead):  # the fresh prompt has the step's lead already, whole
                carried = carried[len(old_lead):].strip()
            prompt = f"{prompt.rstrip()}\n\n{BRIEF_CARRIED}\n\n{carried}\n"
        return Turn(prompt, None)

    def _fresh_session(self, sr: StepRun) -> str:
        """The step goes on in a fresh session (a rollover, a refine round whose session is gone, a replaced brief).
        That session has seen nothing, so a lead built with the gate excerpt for a resumed session is built again with
        the whole report. Returns the lead it had before."""
        old = sr.lead
        sr.session = None
        if sr.lead_fix is not None:
            failed, note = sr.lead_fix
            sr.lead = f"{self._fix_lead(sr, failed, 1, excerpt=False)}{note}"
        return old

    def _result_partial(self, sr: StepRun) -> str:
        """What a resume turn ends with: the one-line reminder, which names the result file. A session with no brief
        has no `_result.md` in its system prompt, so the contract follows the reminder."""
        text = RESULT_REMINDER if sr.brief is not None else f"{RESULT_REMINDER}\n\n{prompt_build.template(self.cfg, prompt_build.RESULT).strip()}"
        return fmt(text, self._values(sr)).strip() + "\n"

    def _refine_prompt(self, sr: StepRun) -> str:
        """A refine round that resumes its session: the note and what it needs, no more. The session already holds the
        step (its preamble, head and body, or its brief), so there is no preamble, no step head and no body again, only
        the lead (gate output, when the round starts in a fix), the refine template filled in, the overlay's skill
        lines (the overlay may have become active since the first round) and the result reminder."""
        rec = self._rec(sr)
        template = prompt_build.template(self.cfg, self.cfg.phase_approval.get("refine_prompt") or prompt_build.DEFAULT_REFINE).strip()
        values = {**self._values(sr), **prompt_build.refine_values(self.ctx, rec)}
        parts = [fmt(template, values)]
        skills = overlays.skill_lines(self.cfg, self.ctx, sr.role, parts[0])
        if skills and self._self_contained(sr):  # the call has no skills listing: the lines name the files
            skills = prompt_build.read_file_skills(skills, self.cfg.project.skills_dir,
                                       resolve=prompt_build.skill_path(self.ctx.repo, self.cfg.project.skills_dir))
        if skills:
            parts.append(skills)
        parts.append(self._result_partial(sr).strip())
        text = "\n\n".join(parts) + "\n"
        return f"{sr.lead}\n\n{text}" if sr.lead else text

    def _continue_prompt(self, sr: StepRun, answers: dict[str, str], approved: dict | None = None,
                         result: bool = True) -> str:
        if answers:
            lines = "\n".join(f"{qid}: {text}" for qid, text in answers.items())
            by = self._answered_by(sr.key)
            who = ("The runner took a precedent's answer for each question" if by == PRECEDENT_BY
                   else "The runner took the option you recommended for each question" if by == AUTO_BY
                   else "A human answered your questions")
            lead = f"{who}:\n\n{lines}\n\nCarry on with the step using these answers."
        elif approved is not None and approved["type"] == "step_reopened":
            lead = str(approved.get("note") or "The runner reopened this step: carry on with it.")
        elif approved is not None:
            progress = self._values(sr)["progress"]
            note = f"Their note: {approved['note']}\n\n" if approved.get("note") else ""
            lead = (
                f"The runner stopped this step ({approved.get('kind')}: {approved.get('summary') or 'no summary'}). "
                f"A human looked at it and approved going on. {note}Carry on where you left off: "
                f"check the work tree and `{progress}`, then finish the step. If a command was denied earlier, "
                "try it once more, because the rules may have changed. If it is denied again, stop as `blocked` "
                "and name the exact command."
            )
        else:
            progress = self._values(sr)["progress"]
            lead = (
                "The runner stopped while this step was running. Carry on where you left off: "
                f"check the work tree and `{progress}`, then finish the step."
            )
        return f"{lead}\n\n{self._result_partial(sr)}" if result else lead

    def _answered_by(self, key: str) -> str | None:
        answered = [e for e in self.run.events.read() if e["type"] == "hitl_answered" and e.get("key") == key]
        return answered[-1].get("by") if answered else None

    def _reminder_prompt(self, sr: StepRun, error: str) -> str:
        return (
            f"The runner found no valid result.json for this step ({error}). "
            "If the step is finished, write the result file now; otherwise finish the step first.\n\n"
            f"{self._result_partial(sr)}"
        )

    def _citation_prompt(self, sr: StepRun, needles: str) -> str:
        return (
            f"The runner answered a question from a precedent, and the spec has no citation of it yet: {needles}. "
            "End the decision's line with the citation, as `(precedent: <that source>)`, under a "
            "`**Resolved (YYYY-MM-DD, from a precedent)**` heading. Then write the result file again.\n\n"
            f"{self._result_partial(sr)}"
        )

    def _spec_git(self, *args: str) -> str | None:
        """A hardened, read-only git call in the work tree; `None` when it fails (the check then stays quiet)."""
        try:
            proc = subprocess.run(["git", *HARDENED, *args], cwd=self.worktree, capture_output=True, text=True,
                                  timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout if proc.returncode == 0 else None

    def _citations_due(self, sr: StepRun, tree: str) -> list[str]:
        """The needles of the applied precedents this step must cite in the spec; empty unless it changed the spec
        (`tree` is the work tree after the step; the caller asks only for a `done` result). A record step owes only its
        own question's citation, any other step the phase's. A precedent the spec already cites at the step's start is
        not due again. Runs that applied no precedent return before any git call."""
        spec = self.ctx.values.get("spec")  # type: ignore[attr-defined]
        if not isinstance(spec, str) or not spec or not sr.start_tree:
            return []
        applied = precedent.applied_events(self.run.events.read(), "")
        record = self.cfg.record_step
        if record is not None and sr.step.id == record.id:
            due = [e for e in applied if isinstance(e.get("question"), str) and isinstance(e.get("key"), str)
                   and (sr.key == f"{e['key']}/record-{e['question']}"
                        or re.fullmatch(re.escape(f"{e['key']}/record-{e['question']}") + r"-\d+", sr.key))]
        else:
            due = [e for e in applied if str(e.get("key") or "").startswith(sr.phase.name + "/")]
        if not due or spec not in changed_paths(self.worktree, sr.start_tree, tree):
            return []
        before = self._spec_git("show", f"{sr.start_tree}:{spec}") or ""
        needles: list[str] = []
        for e in due:
            cite = e.get("cite")
            if not isinstance(cite, str) or not cite or precedent.cite_tag(cite) in before:
                continue
            needle = precedent.cite_needle(cite)
            if needle and needle not in needles:
                needles.append(needle)
        return needles

    def _missing_citations(self, sr: StepRun, tree: str) -> list[str]:
        """The due needles that no line the step added to the spec contains (a plain substring test)."""
        needles = self._citations_due(sr, tree)
        if not needles:
            return []
        spec = str(self.ctx.values.get("spec"))  # type: ignore[attr-defined]
        diff = self._spec_git("diff", "--no-ext-diff", "--no-textconv", "--no-color", "-U0", sr.start_tree, tree,
                              "--", spec)
        if diff is None:
            return []
        added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
        return [n for n in needles if n not in added]

    def stop_report(self, key: str) -> str:
        """What the resolver is told beyond the stop's summary: the inbox page a human would have read."""
        path = self.run.inbox_path(key)
        report = path.read_text(encoding="utf-8") if path.is_file() else "(no report)"
        earlier = self._earlier_resolver_findings(key)
        return f"{report.rstrip()}\n\n{earlier}" if earlier else report

    def _earlier_resolver_findings(self, key: str) -> str:
        """The last few resolver summaries the run has for steps other than `key`, so a second resolver does not
        start from nothing. A summary is model text: one line, cut."""
        found = [(e.get("key"), " ".join(str(e.get("summary") or "").split())[:RESOLVER_FINDING_MAX])
                 for e in self.run.events.read() if e["type"] == "resolve_finished" and e.get("key") != key]
        shown = [f"- `{k}`: {summary}" for k, summary in found if summary][-RESOLVER_FINDINGS_SHOWN:]
        return "### Earlier resolver findings in this run\n\n" + "\n".join(shown) if shown else ""

    def _denied_report(self, key: str, read_only: bool = False) -> str:
        """The inbox section naming what was denied since the last approval, each once, so one fix covers it. A
        `read_only` step's denials are by design, so no rule is suggested for them."""
        seen: dict[str, None] = {}
        for event in step_state.after_approval(self.run.events.read(), key):
            if event["type"] == "permission_denied" and event.get("key") == key:
                tool_input = event.get("input") if isinstance(event.get("input"), dict) else {}
                target = tool_input.get("command") or tool_input.get("file_path") or ""
                seen[f"{event.get('tool')}: {str(target)[:DENIED_TEXT_MAX]}"] = None
        if not seen:
            return ""
        shown = list(seen)[:DENIED_SHOWN]
        more = f"\n- and {len(seen) - len(shown)} more" if len(seen) > len(shown) else ""
        lines = "\n".join(f"- `{line}`" for line in shown)
        if read_only:
            return f"### Denied in this step\n\n{lines}{more}\n\n{READ_ONLY_DENIED}"
        rules = self.worktree / ".claude" / "settings.local.json"
        return (f"### Denied in this step\n\n{lines}{more}\n\nTo allow one in this run, add a narrow rule to `{rules}`. "
                "The session reads the worktree's settings, and a change to `.claude/settings.json` there is a guard "
                "violation. To keep it for later runs, add it to `.claude/settings.json` on the main checkout.")

    def _gate_report(self, failed: list[GateResult]) -> str:
        return failure_report(failed)

    def _fix_lead(self, sr: StepRun, failed: list[GateResult], attempt: int, excerpt: bool) -> str:
        """The fix turn's lead. A session that has seen this step gets `excerpt`: the gate output cut to
        `context.resume_gate_lines`, each gate's log path kept. A step that starts fresh gets the whole report."""
        lead = (
            f"The gates failed (fix attempt {attempt} of {self.cfg.defaults.fix_attempts}). "
            "Fix the cause in this session: never weaken a check, skip a test or add a suppression. "
            "Re-run only what failed (the failing tests, or the one lint or type check), with quiet flags, not the "
            "whole gate, then write the result file again: the runner runs every gate after you."
        )
        report = resume_report(failed, self.cfg.context.resume_gate_lines) if excerpt else self._gate_report(failed)
        return f"{lead}\n\n{report}"

    def _fix_prompt(self, sr: StepRun, failed: list[GateResult]) -> str:
        return f"{self._fix_lead(sr, failed, sr.fixes, excerpt=True)}\n\n{self._result_partial(sr)}"

    def _uncommitted_forbidden(self, tree: str) -> list[str]:
        """Forbidden paths that differ between `HEAD` and `tree` (changes nobody has committed): `guardrails.forbidden_paths`
        and the lane's (`vuln.forbidden`), so a restart or a rebase never adopts an ignore file a vuln run left behind."""
        base = head(self.worktree) + "^{tree}"
        lane = str(self.run.state.get("pipeline") or "")
        patterns = [*self.cfg.guardrails.forbidden_paths, *vuln.forbidden(self.cfg, lane)]
        return [p for p in changed_paths(self.worktree, base, tree) if any(path_matches(p, g) for g in patterns)]

    # -- event log

    def _baseline(self, key: str, since: list[dict], started: dict) -> tuple[str, str] | list[Violation]:
        """`(start_head, start_tree)` the guards compare a resumed step against, or the violations that
        make the step fail before any call.

        The recorded start, unless the runner committed other work since (another task while this one
        was parked, a recorded decision, a person's constraint override): then `HEAD` and the tree as they are now
        (`step_rebased`), so the runner's own commits never count as the agent moving `HEAD`. A rebase is refused when a
        commit since the start is not one the runner recorded (an agent committed), or when the tree
        holds an uncommitted change to a forbidden path: adopting either would hide it from the guards.
        """
        head_sha = started.get("start_head") or head(self.worktree)
        tree = started.get("start_tree") or snapshot(self.worktree)
        rebased = 0
        for event in since:
            if event["type"] == "step_rebased" and event.get("key") == key:
                head_sha, tree, rebased = event["start_head"], event["start_tree"], event["seq"]
        others = [e for e in since if e.get("sha") and e["seq"] > rebased
                  and ((e["type"] == "step_committed" and e.get("key") != key) or e["type"] == "constraint_approved")]
        if not others:
            return head_sha, tree
        ours = {e["sha"] for e in self.run.events.read()
                if e["type"] in RUNNER_COMMITS and e.get("sha")}
        try:
            moved = commits_between(self.worktree, head_sha)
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
        self.run.emit("step_rebased", key=key, start_head=now_head, start_tree=now_tree,
                      reason=f"the runner committed {len(others)} other change(s) since the step started")
        return now_head, now_tree

    def _since_step_started(self, key: str) -> list[dict]:
        """Events from the step's last `step_started` on (empty when it never started)."""
        events = self.run.events.read()
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "step_started" and events[index].get("key") == key:
                return events[index:]
        return []
