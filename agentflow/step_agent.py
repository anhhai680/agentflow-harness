"""Which agent a step runs on, and what that means for a `role: review` step. Pure: it reads no file, clock or `gh`.

A step names its own agent with `agent:`; it falls back to its phase's agent, then to `defaults.agent`.
`config.py` is over the size limit, so these rules live beside it and it imports `step_agent` from here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentflow.config import Config, Phase, Step


def step_agent(cfg: Config, phase: Phase, step: Step) -> str:
    """The agent a step runs on: its own `agent:`, else its phase's, else `defaults.agent`."""
    return step.agent or phase.agent or cfg.defaults.agent


def speculation_writes(cfg: Config, phase: Phase) -> str | None:
    """Why a `role: review` step of `phase` could write while the approval before it waits, or None. The fence holds
    only a step with an `output`; a review step has none, so it must run read-only: its role is in its agent's
    `read_only_roles`, and the agent has a read-only mode (`agents.ADAPTERS`, as the runner reads it). The agent is
    the step's own (`step_agent`), not the phase's."""
    from agentflow.agents import ADAPTERS  # it imports `config`, which imports this module

    for step in phase.steps:
        if step.role != "review":
            continue
        name = step_agent(cfg, phase, step)
        agent = cfg.agents.get(name)
        if not getattr(ADAPTERS.get(name), "takes_read_only_role", False):
            return f"step {step.id} is a `role: review` step agent {name} does not run read-only: {name} has no read-only mode"
        if agent is None or step.role not in agent.read_only_roles:
            return (f"step {step.id} is a `role: review` step agent {name} does not run read-only: add `review` to "
                    f"`agents.{name}.read_only_roles`")
    return None
