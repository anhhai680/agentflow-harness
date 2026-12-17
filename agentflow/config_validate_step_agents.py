"""Part of `config_validate`: the step-level `agent:` key (where it may be set, and which agent it may name) and the
Codex settings that let a Codex review run read-only: the runner holds it with `-s read-only`, so a copy of a sandbox
flag in the command could widen it, and a model with no price row counts 0 toward the budgets."""
from __future__ import annotations

import re

from agentflow.agents import _price_row
from agentflow.config import Phase, Step, _join
from agentflow.step_agent import step_agent

CODEX_SANDBOX_FLAGS = ("-s", "--sandbox", "--full-auto", "--dangerously-bypass-approvals-and-sandbox", "-a",
                       "--ask-for-approval")
EDIT_KEYS = ("commit", "reconciles", "fix_loop", "output", "expect", "gates")


def edit_key(step: Step) -> str | None:
    """The first key that makes `step` edit the tree (or its artifact), else None."""
    return next((key for key in EDIT_KEYS if getattr(step, key)), None)


def _children(step: Step) -> list[Step]:
    return [*step.steps, *(s for s in (step.review, step.fix, step.sync) if s is not None)]


def _refusal(phase: Phase, step: Step) -> str | None:
    """Why a top-level step of `phase` can't set `agent:`, or None: only a `type: agent`, `role: review` step that edits
    nothing, in a phase with no `reconciles` step, may (a reviewer on another agent writes nothing)."""
    if step.type != "agent":
        return f"it is a `{step.type}` step, not `type: agent`"
    if step.role != "review":
        return f"its role is `{step.role}`, not `role: review`"
    key = edit_key(step)
    if key is not None:
        return f"it edits (`{key}`)"
    if any(s.reconciles for s in phase.steps):
        return "its phase has a `reconciles` step, whose revision follows this review on the phase's own agent"
    return None


class _StepAgentChecks:
    def step_agents(self) -> None:
        cfg = self.cfg
        for phase in cfg.phases.values():
            for step in phase.steps:
                self.step_agent_of(phase, step)
                self.nested_agents(step)
        for step in (cfg.record_step, cfg.resolve_step, cfg.retro_step):
            if step is not None:
                if step.agent is not None:
                    self.error(_join(step.path, "agent"), f"step `{step.id}` is the runner's own step: it runs on "
                               f"`defaults.agent`, so it can't set `agent:`")
                self.nested_agents(step)
        self.codex_sandbox()
        self.codex_prices()

    def nested_agents(self, step: Step) -> None:
        for inner in _children(step):
            if inner.agent is not None:
                self.error(_join(inner.path, "agent"), f"step `{inner.id}` is nested in step `{step.id}`: `agent:` is "
                           "set only on a top-level step, and a nested step runs on its parent's agent")
            self.nested_agents(inner)

    def step_agent_of(self, phase: Phase, step: Step) -> None:
        """`agent:` on a top-level step: its shape, the agent it names, and whether the runner can hold it read-only."""
        if step.agent is None:
            return
        path = _join(step.path, "agent")
        reason = _refusal(phase, step)
        if reason is not None:
            self.error(path, f"step `{step.id}` can't set `agent:`: only a top-level `type: agent` step with "
                       f"`role: review` that edits nothing, in a phase with no `reconciles` step, may; {reason}")
        spec = self.cfg.agents.get(step.agent)
        if spec is None:
            self.error(path, f"agent '{step.agent}' is not defined: step `{step.id}` names it in `agent:`")
        elif not spec.enabled:
            fallback = phase.agent or self.cfg.defaults.agent
            self.add("warning", path, f"`agents.{step.agent}` is disabled: step `{step.id}` runs on `{fallback}`, "
                     "single-model")
        elif reason is None and step.agent == "codex" and step.role not in spec.read_only_roles:
            self.error(path, "the runner can't hold it read-only: add `review` to `agents.codex.read_only_roles`")

    def codex_sandbox(self) -> None:
        """While `agents.codex.read_only_roles` is not empty the runner sets the sandbox for a read-only call, so a
        sandbox flag in `command` or `base_args` could widen it."""
        codex = self.cfg.agents.get("codex")
        if codex is None or not codex.read_only_roles:
            return
        for key, args in (("command", codex.command[1:]), ("base_args", codex.base_args)):
            for arg in args:
                if re.split(r"[=\s]", str(arg), maxsplit=1)[0] in CODEX_SANDBOX_FLAGS:
                    self.error(_join("agents.codex", key), f"'{arg}' is not allowed while `read_only_roles` is not "
                               "empty: the runner sets the sandbox for a read-only call, and a copy here could widen it")

    def codex_prices(self) -> None:
        codex = self.cfg.agents.get("codex")
        if codex is None or not codex.enabled:
            return
        for model in dict.fromkeys(codex.models.values()):
            if _price_row(codex.prices, model) is None:
                self.add("warning", "agents.codex.prices", f"no price row for `{model}`: its sessions count 0 toward "
                         "the budgets until a row is added")
