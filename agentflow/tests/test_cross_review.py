"""The pure cross-model review rules (`cross_review`) and the PR body's Review section. Events are built by hand."""

from __future__ import annotations

import dataclasses

import pytest

from agentflow.cross_review import (
    CROSS, SINGLE, ReviewRun, build_agents, can_fall_back, fallback_trigger, label, review_lines, review_runs,
    summary_lines, wanted_agents,
)
from agentflow.feature_lane import render_pr_body
from agentflow.state import Run

KEY = "review/branch_review"
LINE = "`review/branch_review`: codex (gpt-5-codex), cross-model"


def started(key, agent, model):
    return {"type": "step_started", "key": key, "agent": agent, "model": model}


def built(agent, sizing=False):
    return {"type": "agent_started", "role": "build", "agent": agent, "sizing": sizing}


def fell_back(reason, detail="", wanted="codex", ran_on="claude", key=KEY):
    return {"type": "review_agent_fallback", "key": key, "wanted": wanted, "ran_on": ran_on, "reason": reason,
            "detail": detail}


@pytest.fixture
def cfg_with_codex_review(flow_repo):
    def edit(data):
        for step in data["phases"]["review"]["steps"]:
            if step["id"] == "branch_review":
                step["agent"] = "codex"

    return flow_repo.configure({"agents": {"codex": {"enabled": True, "read_only_roles": ["review"]}}}, edit=edit)


def test_codex_after_claude_is_cross_model():
    events = [built("claude"), started(KEY, "codex", "gpt-5-codex")]
    runs = review_runs(events, {KEY: "codex"})
    assert review_lines(runs, build_agents(events, "claude")) == ["`review/branch_review`: codex (gpt-5-codex), cross-model"]


def test_another_model_of_the_same_agent_is_single_model():
    events = [built("claude"), started(KEY, "claude", "opus")]
    assert label(review_runs(events, {KEY: "claude"})[0], build_agents(events, "claude")) == SINGLE


def test_a_fallback_is_single_model_with_its_reason():
    events = [built("claude"), fell_back("not_installed"), started(KEY, "claude", "sonnet")]
    assert review_lines(review_runs(events, {KEY: "codex"}), {"claude"}) == [
        "`review/branch_review`: claude (sonnet), single-model: codex was not installed"]


@pytest.mark.parametrize("reason,detail,text", [
    ("disabled", "", "codex is disabled"),
    ("not_installed", "", "codex was not installed"),
    ("failed", "exit 1, no valid result", "codex failed (exit 1, no valid result)"),
    ("timeout", "step timeout", "codex timed out (step timeout)"),
])
def test_each_fallback_reason_has_its_own_text(reason, detail, text):
    events = [built("claude"), fell_back(reason, detail), started(KEY, "claude", "sonnet")]
    assert review_lines(review_runs(events, {KEY: "codex"}), {"claude"}) == [
        f"`review/branch_review`: claude (sonnet), single-model: {text}"]


def test_the_last_start_and_the_last_fallback_before_it_win():
    events = [fell_back("timeout", "step timeout"), started(KEY, "claude", "sonnet"),
              fell_back("failed", "exit 2, no valid result"), started(KEY, "claude", "opus"),
              fell_back("disabled")]  # a fallback after the last start belongs to a later attempt
    (run,) = review_runs(events, {KEY: "codex"})
    assert run == ReviewRun(KEY, "codex", "claude", "opus", "failed", "exit 2, no valid result")


def test_a_review_that_ran_on_the_wanted_agent_has_no_reason_even_after_an_earlier_fallback():
    events = [fell_back("failed", "exit 1, no valid result"), started(KEY, "codex", "gpt-5-codex")]
    (run,) = review_runs(events, {KEY: "codex"})
    assert (run.ran_on, run.reason, run.detail) == ("codex", None, "")


def test_a_step_that_never_started_has_no_run():
    assert review_runs([built("claude")], {KEY: "codex"}) == []


def test_no_build_step_uses_the_configured_agent():
    assert build_agents([], "claude") == {"claude"}


def test_build_agents_are_those_that_built_and_not_the_sizers():
    events = [built("claude"), built("codex"), built("gemini", sizing=True),
              {"type": "agent_started", "role": "review", "agent": "grok", "sizing": False}]
    assert build_agents(events, "claude") == {"claude", "codex"}


def test_a_codex_build_makes_a_codex_review_single_model():
    events = [built("codex"), started(KEY, "codex", "gpt-5-codex")]
    assert review_lines(review_runs(events, {KEY: "codex"}), build_agents(events, "claude")) == [
        "`review/branch_review`: codex (gpt-5-codex), single-model"]


@pytest.mark.parametrize("kw,expected", [
    (dict(timed_out=True), ("timeout", "step timeout")),
    (dict(stalled=True), ("timeout", "idle watchdog")),
    (dict(refused_flag="--output-last-message"), ("failed", "refused --output-last-message")),
    (dict(result_error="no result.json"), ("failed", "exit 1, no valid result")),
    (dict(timed_out=True, stalled=True, refused_flag="-s", result_error="x"), ("timeout", "step timeout")),
    (dict(stalled=True, refused_flag="-s", result_error="x"), ("timeout", "idle watchdog")),
    (dict(refused_flag="-s", result_error="x"), ("failed", "refused -s")),
    (dict(), None),
])
def test_fallback_trigger(kw, expected):
    args = dict(timed_out=False, stalled=False, refused_flag=None, exit_code=1, result_error=None) | kw
    assert fallback_trigger(**args) == expected


def test_pr_line_detail_is_one_short_line():
    detail = "line one " + "x" * 300 + "\nline two\u202e\u200b"
    run = ReviewRun(KEY, "codex", "claude", "sonnet", "failed", detail)
    (line,) = review_lines([run], {"claude"})
    prefix = "`review/branch_review`: claude (sonnet), single-model: codex failed ("
    assert line.startswith(prefix) and line.endswith(")") and "\n" not in line
    shown = line[len(prefix):-1]
    assert len(shown) <= 80 and shown.startswith("line one xxx") and "\u202e" not in line and "\u200b" not in line


def test_wanted_agents_and_summary_lines_from_config(cfg_with_codex_review, flow_repo):
    cfg = cfg_with_codex_review
    assert wanted_agents(cfg, "feature") == {KEY: "codex"}
    assert wanted_agents(cfg, "vuln") == {}  # branch_review is not a vuln step
    events = [built("claude"), started(KEY, "codex", "gpt-5-codex")]
    assert summary_lines(cfg, events, "feature") == [LINE]
    assert summary_lines(cfg, events, "feature", phase="review") == [LINE]
    assert summary_lines(cfg, events, "feature", phase="build") == []
    plain = flow_repo.configure()
    assert wanted_agents(plain, "feature") == {}
    assert summary_lines(plain, events, "feature") == []


def test_summary_lines_use_the_build_phase_agent_as_the_configured_one(cfg_with_codex_review):
    cfg = cfg_with_codex_review
    cfg.phases["build"].agent = "codex"  # no build event in the log: the build phase's agent built
    assert summary_lines(cfg, [started(KEY, "codex", "gpt-5-codex")], "feature") == [
        "`review/branch_review`: codex (gpt-5-codex), single-model"]


def test_a_step_on_its_phases_own_agent_is_not_a_wanted_agent(cfg_with_codex_review):
    cfg = cfg_with_codex_review
    cfg.phases["review"].agent = "codex"
    assert wanted_agents(cfg, "feature") == {}


def test_can_fall_back_only_on_the_wanted_agent(cfg_with_codex_review):
    cfg = cfg_with_codex_review
    phase = cfg.phases["review"]
    step = next(s for s in phase.steps if s.id == "branch_review")
    plain = dataclasses.replace(step, agent=None)
    assert can_fall_back(cfg, phase, step, "codex") is True
    assert can_fall_back(cfg, phase, step, "claude") is False  # already on the fallback
    assert can_fall_back(cfg, phase, plain, "claude") is False  # no `agent:` of its own
    phase.agent = "codex"
    assert can_fall_back(cfg, phase, step, "codex") is False  # its phase's own agent: there is nothing to fall back to


def test_pr_body_has_a_review_section_only_when_a_step_sets_agent(flow_repo, cfg_with_codex_review):
    run = Run.create(cfg_with_codex_review, flow_repo.root, "feature", {"module": "demo"})
    run.emit("agent_started", role="build", agent="claude", sizing=False, session_id="s1", pid=1)
    run.emit("step_started", key=KEY, agent="codex", model="gpt-5-codex")
    assert f"## Review\n\n{LINE}\n\n" in render_pr_body(run, cfg=cfg_with_codex_review)
    plain = flow_repo.configure()
    assert "## Review" not in render_pr_body(run, cfg=plain)  # the same events, no step sets `agent:`
    assert "## Review" not in render_pr_body(run)  # no cfg, no section
