"""Cross-model review in a run: a step that names its own agent (`agent:`) runs on it, and when that agent cannot do the
step it runs again, once, on its phase's agent, with the reason recorded (`review_agent_fallback`) and shown on the pull
request. The rules (what counts as a fallback, the reasons) are pure and in `cross_review`; this is the `Executor`'s part.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from agentflow.config import resolve_model
from agentflow.cross_review import can_fall_back, fallback_trigger
from agentflow.step_agent import step_agent

if TYPE_CHECKING:
    from agentflow.lanes import _Called, _StepRun, _Turn

    from agentflow.config import Phase, Step
    from agentflow.hitl import StepResult


class CrossReviewLane:
    """An `Executor` mixin. It reads `cfg`, `run`, `agents`, `overrides` and `dry_run` of the executor, and its `_call`,
    `_prompt`, `_read_result`, `_task_payload` and `_set_caps`."""

    def pick_agent(self, phase: Phase, step: Step, key: str, started: dict | None, resuming: bool) -> str:
        """The agent `step` runs on at a start. A step that resumes keeps the one its `step_started` names, whatever the
        config says now. Otherwise it is the step's own (`step_agent`); when that agent is not enabled and the step may fall
        back, it is the phase's, and the fallback is recorded (a dry run records nothing). The disabled agent is never
        touched."""
        if resuming and started is not None and started.get("agent"):
            return str(started["agent"])
        wanted = step_agent(self.cfg, phase, step)
        if wanted in self.agents or not can_fall_back(self.cfg, phase, step, wanted):
            return wanted
        ran_on = phase.agent or self.cfg.defaults.agent
        if not self.dry_run:
            self.run.emit("review_agent_fallback", key=key, wanted=wanted, ran_on=ran_on, reason="disabled", detail="")
        return ran_on

    def model_for(self, phase: Phase, step: Step, role: str, agent_name: str) -> tuple[str, str]:
        """`resolve_model` for a start of `step` on `agent_name`. When that is not the step's own agent (a fallback), the
        step's `agent:` is dropped, so the models of its phase's agent and a `--model` override apply."""
        own = step_agent(self.cfg, phase, step) == agent_name
        return resolve_model(self.cfg, phase, step if own else dataclasses.replace(step, agent=None), role, self.overrides)

    def may_fall_back(self, sr: _StepRun) -> bool:
        """The attempt runs on the step's own agent, which is not its phase's: a failed one may run again on the phase's.
        After `fall_back` it is False, so an attempt falls back at most once."""
        return can_fall_back(self.cfg, sr.phase, sr.step, sr.agent_name)

    def fall_back(self, sr: _StepRun, reason: str, detail: str) -> _Turn:
        """Record the fallback and move the step to its phase's agent: a fresh session with a new brief, the model the
        phase gives (a `--model` override counts again: it was skipped for the step's own agent), and a new
        `step_started` on the same baseline. Returns its first turn."""
        from agentflow.lanes import _Turn

        ran_on = sr.phase.agent or self.cfg.defaults.agent
        agent = self.agents.get(ran_on)
        if agent is None:
            raise ValueError(f"agent {ran_on!r} is not enabled; phase {sr.phase.name!r} needs it")
        self.run.emit("review_agent_fallback", key=sr.key, wanted=sr.agent_name, ran_on=ran_on, reason=reason, detail=detail)
        sr.agent_name, sr.agent = ran_on, agent
        sr.model, source = self.model_for(sr.phase, sr.step, sr.role, ran_on)
        sr.session, sr.reminded = None, False
        self._set_caps(sr, None)
        turn = _Turn(self._prompt(sr), None)  # a fresh session: its read-only setting and its brief are decided here
        refine = self.run.state.get("refine") or {}
        round_ = refine.get("round") if sr.mode == "refine" and refine.get("phase") == sr.phase.name else None
        self.run.emit("step_started", key=sr.key, phase=sr.phase.name, agent=sr.agent_name, model=sr.model,
                      model_source=source, effort=sr.effort, mode=sr.mode, round=round_, start_head=sr.start_head,
                      start_tree=sr.start_tree, task=self._task_payload(sr.key))
        return turn

    def call_or_fall_back(self, sr: _StepRun, turn: _Turn) -> _Called | _Turn:
        """`_call`'s result; or, when the step's own agent is not installed (its program is missing) and the step may
        fall back, the first turn on its phase's agent."""
        try:
            return self._call(sr, turn)
        except FileNotFoundError as exc:
            spec = self.cfg.agents.get(sr.agent_name)  # only the agent's own program: a missing cwd or file is another error
            if not (self.may_fall_back(sr) and spec is not None and spec.command and exc.filename == spec.command[0]):
                raise
            return self.fall_back(sr, "not_installed", "")

    def fallback_check(self, sr: _StepRun, called: _Called) -> tuple[_Turn | None, tuple[StepResult | None, str] | None]:
        """After a call that passed the guards: `(turn, None)` when it calls for a fallback (the turn is the first on the
        phase's agent), else `(None, result)` with the result read from the call (`_read_result`, read once; None when
        nothing was read), which the step's usual handling takes as it is. `(None, None)` when the step may not fall back."""
        if not self.may_fall_back(sr):
            return None, None
        out = called.outcome
        flag = out.interruption.detail if out.interruption is not None and out.interruption.kind == "cli_flags" else None
        read = None if out.timed_out or out.stalled or flag else self._read_result(sr)
        found = fallback_trigger(timed_out=out.timed_out, stalled=out.stalled, refused_flag=flag, exit_code=out.exit_code,
                                 result_error=None if read is None or read[0] is not None else read[1])
        return (self.fall_back(sr, *found), None) if found else (None, read)
