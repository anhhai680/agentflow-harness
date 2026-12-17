"""`validate` for the step-level `agent:` key: where it may be set, and a Codex review the runner can't hold read-only."""
from __future__ import annotations

import pytest

from agentflow.config import Issue, load_config
from conftest import with_doubt
from test_config import errors, issues_for, phase_step, ramp_errors

PRICE = {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write_5m": 1.25, "cache_write_1h": 1.25}
CODEX_ON = {"enabled": True, "read_only_roles": ["review"], "prices": {"gpt-5-codex": PRICE}}
REVIEW_CODEX = "the runner can't hold it read-only: add `review` to `agents.codex.read_only_roles`"


def patch(codex: dict | None = None, **step_agents: str):
    """A config patch: `agents.codex` updated by `codex`, and `agent:` set on `phase/step_id` keys (`review__branch_review`)."""
    def apply(data: dict) -> None:
        if codex is not None:
            data["agents"]["codex"].update(codex)
        for key, agent in step_agents.items():
            phase, step_id = key.split("__", 1)
            phase_step(data, phase, step_id)["agent"] = agent
    return apply


def index_of(tmp_cfg, phase: str, step_id: str, edit=None) -> int:
    return [s.id for s in load_config(tmp_cfg(edit)).phases[phase].steps].index(step_id)


def at(issues: list[Issue], path: str, level: str | None = None) -> list[Issue]:
    return [i for i in issues if i.path == path and (level is None or i.level == level)]


def test_branch_review_on_codex_is_accepted(tmp_cfg):
    issues = issues_for(tmp_cfg, patch(CODEX_ON, review__branch_review="codex"))
    assert errors(issues) == []
    assert issues == issues_for(tmp_cfg, patch(CODEX_ON))  # the step agent adds no issue of its own


@pytest.mark.parametrize("phase,step_id", [("review", "fix_findings"), ("review", "plan_fixes")])
def test_agent_refused_on_an_editing_or_non_review_step(tmp_cfg, phase, step_id):
    issues = issues_for(tmp_cfg, patch(CODEX_ON, **{f"{phase}__{step_id}": "codex"}))
    found = at(issues, f"phases.{phase}.steps[{index_of(tmp_cfg, phase, step_id)}].agent", "error")
    assert len(found) == 1
    assert f"`{step_id}`" in found[0].message and "its role is `" in found[0].message


def test_agent_refused_on_a_review_step_that_edits(tmp_cfg):
    def commits(data: dict) -> None:
        patch(CODEX_ON, review__branch_review="codex")(data)
        phase_step(data, "review", "branch_review")["commit"] = True
    found = at(issues_for(tmp_cfg, commits), "phases.review.steps[4].agent", "error")
    assert len(found) == 1 and "branch_review" in found[0].message and "`commit`" in found[0].message


def test_agent_refused_on_plan_review(tmp_cfg):
    def on_plan_review(data: dict) -> None:
        with_doubt(data)  # a doubt review and its reconcile step in `plan`
        patch(CODEX_ON, plan__plan_review="codex")(data)
    path = f"phases.plan.steps[{index_of(tmp_cfg, 'plan', 'plan_review', with_doubt)}].agent"
    found = at(issues_for(tmp_cfg, on_plan_review), path, "error")
    assert len(found) == 1 and "reconciles" in found[0].message  # the plan phase has a reconciling step


def test_agent_refused_on_a_nested_review(tmp_cfg):
    def nested(data: dict) -> None:
        patch(CODEX_ON)(data)
        phase_step(data, "build", "build")["review"]["agent"] = "codex"
    found = at(issues_for(tmp_cfg, nested), "phases.build.steps[1].review.agent", "error")
    assert len(found) == 1 and "nested" in found[0].message


def test_agent_refused_on_the_runners_own_steps(tmp_cfg):
    def on_record(data: dict) -> None:
        patch(CODEX_ON)(data)
        data["record_step"]["agent"] = "codex"
    found = at(issues_for(tmp_cfg, on_record), "record_step.agent", "error")
    assert len(found) == 1 and "runner's own step" in found[0].message


def test_unknown_step_agent_is_an_error(tmp_cfg):
    issues = issues_for(tmp_cfg, patch(review__branch_review="ghost"))
    found = at(issues, "phases.review.steps[4].agent", "error")
    assert len(found) == 1 and "ghost" in found[0].message


def test_disabled_step_agent_is_a_warning(tmp_cfg):
    issues = issues_for(tmp_cfg, patch(review__branch_review="codex"))
    assert [i.message for i in issues if i.level == "warning" and i.path == "phases.review.steps[4].agent"] == [
        "`agents.codex` is disabled: step `branch_review` runs on `claude`, single-model"]
    assert at(issues, "phases.review.steps[4].agent", "error") == []


def test_disabled_step_agent_falls_back_to_the_phase_agent(tmp_cfg):
    def phase_on_claude(data: dict) -> None:
        patch(review__branch_review="codex")(data)
        data["phases"]["review"]["agent"] = "claude"
        data["agents"]["claude"]["enabled"] = True
    messages = [i.message for i in at(issues_for(tmp_cfg, phase_on_claude), "phases.review.steps[4].agent", "warning")]
    assert messages == ["`agents.codex` is disabled: step `branch_review` runs on `claude`, single-model"]


def test_codex_step_without_review_in_read_only_roles(tmp_cfg):
    issues = issues_for(tmp_cfg, patch({"enabled": True, "prices": {"gpt-5-codex": PRICE}}, review__branch_review="codex"))
    found = at(issues, "phases.review.steps[4].agent", "error")
    assert [i.message for i in found] == [REVIEW_CODEX]


@pytest.mark.parametrize("flag", ["-s", "--full-auto", "--dangerously-bypass-approvals-and-sandbox",
                                  "--sandbox=danger-full-access", "-a", "--ask-for-approval"])
def test_codex_sandbox_flags_refused_while_read_only_roles_set(tmp_cfg, flag):
    issues = issues_for(tmp_cfg, patch({**CODEX_ON, "base_args": ["exec", "--json", flag]}))
    found = at(issues, "agents.codex.base_args", "error")
    assert len(found) == 1 and flag in found[0].message and "read_only_roles" in found[0].message


def test_codex_sandbox_flag_in_the_command_is_refused(tmp_cfg):
    found = at(issues_for(tmp_cfg, patch({**CODEX_ON, "command": ["codex", "-s read-only"]})), "agents.codex.command", "error")
    assert len(found) == 1 and "-s read-only" in found[0].message


def test_codex_sandbox_flags_allowed_without_read_only_roles(tmp_cfg):
    issues = issues_for(tmp_cfg, patch({"enabled": True, "base_args": ["exec", "--json", "--full-auto", "-s", "workspace-write"],
                                        "prices": {"gpt-5-codex": PRICE}}))
    assert at(issues, "agents.codex.base_args") == []


def test_enabled_codex_without_a_price_row_warns(tmp_cfg):
    issues = issues_for(tmp_cfg, patch({"enabled": True, "read_only_roles": ["review"]}))
    found = at(issues, "agents.codex.prices", "warning")
    assert len(found) == 1 and "gpt-5-codex" in found[0].message and "count 0 toward the budgets" in found[0].message


def test_codex_price_row_matches_a_model_by_prefix(tmp_cfg):
    issues = issues_for(tmp_cfg, patch({"enabled": True, "models": {"review": "gpt-5-codex-2026"},
                                        "prices": {"gpt-5-codex": PRICE}}))
    assert at(issues, "agents.codex.prices") == []


def test_disabled_codex_without_a_price_row_is_quiet(tmp_cfg):
    assert at(issues_for(tmp_cfg, patch({"enabled": False})), "agents.codex.prices") == []


def test_codex_read_only_roles_no_longer_warns(tmp_cfg):
    issues = issues_for(tmp_cfg, patch({**CODEX_ON}))
    assert [i for i in issues if i.path == "agents.codex.read_only_roles"] == []


def test_a_speculated_review_on_codex_is_held_read_only(tmp_cfg):
    def on_codex(data: dict) -> None:
        data["agents"]["codex"].update(CODEX_ON)
        data["phases"]["plan"]["agent"] = "codex"
    assert ramp_errors(tmp_cfg, {"speculate": ["plan"]}, on_codex) == []  # Codex runs a review step in its sandbox
