"""The security overlay on one session: a step whose `extra` says so is a security review, whatever its paths."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agentflow import overlays
from agentflow.config import Phase, Step

AGENT = "security-auditor"  # the `python` pack's overlays.security.review_agent
SKILL = "security-and-hardening"  # ... and its add_skills.review
LINE = f"Also use the `{SKILL}` skill."
# The same line in the prompt of a read-only session (a review), which names the skill's file instead.
SKILL_FILE = f"{SKILL}/SKILL.md` and follow it"


def security_extra() -> dict[str, str]:
    return {overlays.SECURITY_EXTRA: "1"}


def step_of(cfg, step_id: str) -> Step:
    return next(step for phase in cfg.phases.values() for step in phase.steps if step.id == step_id)


@pytest.fixture
def ctx(flow_repo):
    """A run whose paths are not security paths."""
    ctx = flow_repo.executor(flow_repo.new_run()).ctx
    assert overlays.security_path(flow_repo.cfg, ctx) is False
    return ctx


def late_review() -> tuple[Phase, Step]:
    step = Step(id="late_review", type="agent", skill="test-driven-development", role="review", prompt="step.md")
    return Phase(name="build", agent=None, model="sonnet", skip_if=None, steps=[step]), step


def test_only_a_security_session_gets_the_agent(cfg):
    review = replace(step_of(cfg, "branch_review"), id="late_review")
    assert overlays.agent_profile(cfg, review) is None
    assert overlays.agent_profile(cfg, review, security=True) == AGENT


def test_the_security_review_step_keeps_its_agent(cfg):
    assert overlays.agent_profile(cfg, step_of(cfg, "security_review")) == AGENT


def test_only_a_security_session_gets_the_skill_line(flow_repo, ctx):
    assert overlays.skill_lines(flow_repo.cfg, ctx, "review", "") == ""
    assert overlays.skill_lines(flow_repo.cfg, ctx, "review", "", security=True) == LINE


@pytest.mark.parametrize(("security", "expected"), [
    ({"add_skills": {"review": SKILL}, "review_agent": AGENT}, True),
    ({"add_skills": {"review": SKILL}}, False),
    ({"add_skills": {"plan": SKILL}, "review_agent": AGENT}, False),
    ({}, False),
], ids=["both", "skill_only", "agent_only", "neither"])
def test_complete_needs_both_halves(cfg, security, expected):
    assert overlays.complete(replace(cfg, overlays={"security": security})) is expected


def test_the_session_carries_both(flow_repo, ctx):
    run = flow_repo.run
    phase, step = late_review()
    executor = flow_repo.executor(run)
    assert executor.run_agent_step(phase, step, "build/plain", size=False) == "done"
    assert executor.run_agent_step(phase, step, "build/secure", extra=security_extra(), size=False) == "done"
    plain, secure = (call["argv"] for call in flow_repo.calls())
    assert "--agent" not in plain and SKILL_FILE not in plain[-1]
    assert secure[secure.index("--agent") + 1] == AGENT
    assert SKILL_FILE in secure[-1]


def test_the_dry_run_command_carries_both(flow_repo, ctx):
    phase, step = late_review()
    argv = flow_repo.executor(flow_repo.run).dry_agent_argv(phase, step, "build/secure", extra=security_extra())
    assert argv[argv.index("--agent") + 1] == AGENT
    assert SKILL_FILE in argv[-1]


def test_a_refine_round_of_a_security_session_carries_both(flow_repo, ctx):
    run = flow_repo.run
    phase, step = late_review()
    assert flow_repo.executor(run).run_agent_step(phase, step, "build/secure", extra=security_extra(), size=False) == "done"
    run.emit("phase_approval_raised", phase="build", summary="ok?")
    run.emit("phase_rejected", by="human", phase="build", round=1, note="look again")
    flow_repo.script({"build/secure": [{"result": {"status": "unchanged", "summary": "nothing to change"}}]})
    assert flow_repo.executor(run).run_agent_step(
        phase, step, "build/secure", extra=security_extra(), mode="refine", size=False) == "done"
    argv = flow_repo.calls()[1]["argv"]
    assert "--resume" in argv
    assert argv[argv.index("--agent") + 1] == AGENT
    assert SKILL_FILE in argv[-1]
