"""A step that names its own agent runs on it, and falls back to its phase's agent, once, with the reason recorded:
`branch_review` on Codex (the scripted `fake_codex.py`) in the `python` fixture pack, the rest on the fake Claude."""

from __future__ import annotations

import sys

import pytest

from agentflow import lanes
from agentflow.agents import make_agents
from agentflow.conditions import make_ctx
from agentflow.feature_lane import render_pr_body
from agentflow.hitl import reject
from agentflow.lanes import Executor
from agentflow.pipeline import RunOptions, advance, start
from agentflow.run_control import retry
from agentflow.state import Run
from conftest import ENGINE, deep_merge

KEY = "review/branch_review"
FIX = "review/fix_findings"
DONE = {"status": "done", "summary": "reviewed", "findings": []}
BLOCKING = {"severity": "blocking", "file": "src/one.py", "line": 3, "text": "Thiếu kiểm tra quyền"}
QUESTION = {"id": "q1", "question": "Lưu trong bao lâu?", "options": [{"key": "A", "label": "1 giờ", "recommended": True}],
            "evidence": [], "kind": "other"}
NOTE = "Sửa lỗi kiểm tra quyền"
CLAUDE_DONE = {"result": DONE}
CODEX_FAILS = {"exit": 1, "no_result": True}  # the CLI dies after its message: no result file
FIXED = {"write": {"fixed.py": "x = 1\n"}, "result": {"status": "done", "summary": "fixed"}}
PRICES = {"gpt-5-codex": {"input": 8.0, "output": 40.0, "cache_read": 0.8}}  # USD per 1M tokens
PIPE = {"gate_sets": {"build": ["ok"], "verify": ["ok"]}}


def pairs(argv: list[str]) -> set[tuple[str, str]]:
    return set(zip(argv, argv[1:]))


class Lane:
    """The `python` pack with `agent: codex` on `branch_review` and Codex on the scripted `fake_codex.py`."""

    def __init__(self, flow_repo) -> None:
        self.flow = flow_repo
        self.setup()

    def setup(self, patch: dict | None = None, own_agent: bool = True) -> None:
        codex = {"enabled": True, "command": [sys.executable, str(ENGINE / "tests" / "fake_codex.py")],
                 "read_only_roles": ["review"], "prices": PRICES}

        def edit(data: dict) -> None:
            for step in data["phases"]["review"]["steps"]:
                if step["id"] == "branch_review" and own_agent:
                    step["agent"] = "codex"

        self.cfg = self.flow.configure(deep_merge({**PIPE, "agents": {"codex": codex}}, patch or {}), edit=edit)
        self.run = self.flow.new_run()

    @property
    def phase(self):
        return self.cfg.phases["review"]

    @property
    def step(self):
        return next(step for step in self.phase.steps if step.id == "branch_review")

    def executor(self, overrides: dict[str, str] | None = None, run: Run | None = None) -> Executor:
        run = run or self.run
        ctx = make_ctx(self.cfg, self.flow.root, run.state["pipeline"], run.state["params"], run)
        return Executor(self.cfg, run, make_agents(self.cfg), ctx, overrides or {})

    def review(self, executor: Executor | None = None) -> str:
        return (executor or self.executor()).run_agent_step(self.phase, self.step, KEY)

    def script(self, acts: dict[str, list[dict]]) -> None:
        self.flow.script(acts)

    def events(self, etype: str) -> list[dict]:
        return self.flow.events(self.run, etype)

    def calls(self, agent: str) -> list[dict]:
        """The calls of `branch_review` itself (not its sizer's) on `agent`."""
        return [c for c in self.flow.calls() if c["step"] == KEY and c.get("agent", "claude") == agent]

    def agents_started(self) -> list[str]:
        """The agent of each call `branch_review` started, in order."""
        return [e["agent"] for e in self.events("agent_started") if e["step"] == KEY and not e.get("sizing")]

    def fallbacks(self) -> list[tuple[str, str, str]]:
        return [(e["wanted"], e["ran_on"], e["reason"]) for e in self.events("review_agent_fallback")]

    def pipeline(self) -> Run:
        """A run that walks the `review` phase alone."""
        return start(self.cfg, self.flow.root, "feature", {"module": "demo"},
                     RunOptions(from_phase="review", to_phase="review"))

    def go(self, run: Run) -> str:
        return advance(run, self.cfg, RunOptions())


@pytest.fixture
def lane(flow_repo) -> Lane:
    return Lane(flow_repo)


def last_started(run: Run) -> dict[str, dict]:
    return {e["key"]: e for e in run.events.read() if e["type"] == "step_started"}


def test_branch_review_runs_on_codex_and_fix_findings_on_the_phase_agent(lane):
    lane.script({KEY: [{"result": {**DONE, "findings": [BLOCKING]}}, CLAUDE_DONE], FIX: [FIXED]})
    run = lane.pipeline()
    assert lane.go(run) == "awaiting_approval"
    reject(run, "review", by="me", note=NOTE)  # its finding opens a refine round
    assert lane.go(run) == "awaiting_approval"

    started = last_started(run)
    assert started[KEY]["agent"] == "codex" and started[KEY]["model"] == "gpt-5-codex"
    assert started[FIX]["agent"] == "claude"
    argv = lane.calls("codex")[0]["argv"]
    assert ("-s", "read-only") in pairs(argv) and ("-m", "gpt-5-codex") in pairs(argv)
    assert ("--output-last-message", str(run.agent_result_path(KEY))) in pairs(argv)
    assert [c for c in lane.flow.calls() if c["step"] == FIX and c.get("agent") == "codex"] == []
    assert [e for e in run.events.read() if e["type"] == "review_agent_fallback"] == []


def test_refine_round_reruns_review_on_codex(lane):
    lane.script({KEY: [{"result": {**DONE, "findings": [BLOCKING]}}, CLAUDE_DONE], FIX: [FIXED]})
    run = lane.pipeline()
    assert lane.go(run) == "awaiting_approval"
    reject(run, "review", by="me", note=NOTE)
    assert lane.go(run) == "awaiting_approval"

    codex = [c for c in lane.flow.calls() if c["step"] == KEY and c.get("agent") == "codex"]
    assert len(codex) == 2  # the first review and the refine round's: both on Codex, both fresh and read-only
    for call in codex:
        assert "resume" not in call["argv"] and ("-s", "read-only") in pairs(call["argv"])
    assert BLOCKING["text"] in codex[1]["argv"][-1]  # the second one is told what the first found
    assert [c for c in lane.flow.calls() if c["step"] == KEY and "agent" not in c] == []  # Claude took none of them


def test_refine_round_after_a_fallback_starts_fresh_on_the_steps_agent(lane):
    lane.script({KEY: [CODEX_FAILS, {"result": {**DONE, "findings": [BLOCKING]}}, CLAUDE_DONE], FIX: [FIXED]})
    run = lane.run = lane.pipeline()  # the helpers read the events of `lane.run`
    assert lane.go(run) == "awaiting_approval"
    assert lane.fallbacks() == [("codex", "claude", "failed")]  # round one ran on Claude, which holds its own session
    reject(run, "review", by="me", note=NOTE)
    assert lane.go(run) == "awaiting_approval"

    assert lane.fallbacks() == [("codex", "claude", "failed")]  # round two did not fall back again
    assert lane.agents_started()[-1] == "codex"
    last = lane.calls("codex")[-1]  # round two: Codex, its own model, no session carried over from Claude
    assert "resume" not in last["argv"] and ("-m", "gpt-5-codex") in pairs(last["argv"])


@pytest.mark.parametrize("reason,patch,acts", [
    ("disabled", {"agents": {"codex": {"enabled": False}}}, [CLAUDE_DONE]),
    ("not_installed", {"agents": {"codex": {"command": ["/nonexistent/codex"]}}}, [CLAUDE_DONE]),
    ("failed", {}, [CODEX_FAILS, CLAUDE_DONE]),
    ("timeout", {}, [{"sleep": 5, "result": DONE}, CLAUDE_DONE]),
])
def test_each_trigger_falls_back_once_and_reruns_fresh(lane, monkeypatch, reason, patch, acts):
    if reason == "timeout":  # `step_timeout_min` is whole minutes: hold every call to one second instead
        monkeypatch.setattr(lanes.Executor, "_timeout_s", lambda self, wave=False: 1)
    lane.setup(patch)
    lane.script({KEY: acts})
    assert lane.review() == "done"

    assert lane.fallbacks() == [("codex", "claude", reason)]
    codex_ran = reason in ("failed", "timeout")
    assert lane.agents_started() == (["codex", "claude"] if codex_ran else ["claude"])
    assert len(lane.calls("codex")) == (1 if codex_ran else 0)  # a disabled agent is never touched
    claude = lane.calls("claude")
    assert len(claude) == 1 and "--resume" not in claude[0]["argv"]
    assert lane.events("step_started")[-1]["agent"] == "claude"
    assert lane.run.refresh()["steps"][KEY]["agent"] == "claude"


def test_fenced_final_message_falls_back_once(lane):
    lane.script({KEY: [{"result_raw": "```json\n" + '{"status": "done", "summary": "ok"}' + "\n```"}, CLAUDE_DONE]})
    assert lane.review() == "done"
    assert [reason for _, _, reason in lane.fallbacks()] == ["failed"]
    assert lane.events("result_reminded") == []  # a reminder would keep the step on Codex


def test_needs_human_result_does_not_fall_back(lane):
    lane.script({KEY: [{"result": {"status": "needs_human", "summary": "which one?", "questions": [QUESTION]}}]})
    assert lane.review() == "stopped"
    assert lane.fallbacks() == [] and lane.calls("claude") == []
    assert [e["kind"] for e in lane.events("hitl_raised")] == ["needs_human"]


def test_read_only_edit_does_not_fall_back(lane):
    lane.script({KEY: [{"write": {"stray.txt": "x\n"}, "result": DONE}]})
    assert lane.review() == "stopped"
    assert lane.fallbacks() == [] and lane.calls("claude") == []
    assert lane.run.refresh()["steps"][KEY]["status"] == "failed"
    assert "read_only_edit" in str(lane.events("guard_tripped"))


def test_restart_after_fallback_stays_on_fallback_agent(lane, monkeypatch):
    lane.script({KEY: [CODEX_FAILS, CLAUDE_DONE]})
    original = lanes.Executor._call

    def dies_on_claude(self, sr, turn):
        if sr.key == KEY and sr.agent_name == "claude":
            raise RuntimeError("the runner was killed")
        return original(self, sr, turn)

    monkeypatch.setattr(lanes.Executor, "_call", dies_on_claude)
    with pytest.raises(RuntimeError):
        lane.review()
    assert lane.fallbacks() == [("codex", "claude", "failed")]
    monkeypatch.setattr(lanes.Executor, "_call", original)

    assert lane.review(lane.executor()) == "done"  # a new runner resumes the step
    assert lane.agents_started() == ["codex", "claude"]  # on Claude: Codex is not asked again
    assert len(lane.calls("codex")) == 1 and len(lane.fallbacks()) == 1
    codex_session = lane.events("agent_session")[0]["session_id"]  # Codex opened a session before it failed
    assert codex_session
    [claude] = lane.calls("claude")
    assert "--resume" not in claude["argv"] and codex_session not in claude["argv"]  # a fresh session, not Codex's


def test_retry_starts_again_from_the_steps_agent(lane):
    # Codex fails, Claude takes over and edits the tree (a review session before it was read-only): the step fails
    lane.script({KEY: [CODEX_FAILS, {"write": {"stray.txt": "x\n"}, "result": DONE}, CLAUDE_DONE]})
    assert lane.review() == "stopped"
    assert lane.run.refresh()["steps"][KEY]["status"] == "failed"
    (lane.flow.root / "stray.txt").unlink()
    retry(lane.run, KEY, by="me")  # `agentflow retry`: it clears the guard stop, then puts the step back to pending

    assert lane.review() == "done"
    assert lane.agents_started() == ["codex", "claude", "codex"]  # a retry is a new start, on the step's own agent
    assert [e["agent"] for e in lane.events("step_started")][-1] == "codex"
    assert len(lane.fallbacks()) == 1


def test_fallback_session_takes_cli_override(lane):
    lane.script({KEY: [CODEX_FAILS, CLAUDE_DONE]})
    assert lane.review(lane.executor({"review": "opus"})) == "done"
    assert ("-m", "gpt-5-codex") in pairs(lane.calls("codex")[0]["argv"])  # the override names the phase agent's model
    assert ("--model", "opus") in pairs(lane.calls("claude")[0]["argv"])
    started = lane.events("step_started")
    assert (started[-1]["model"], started[-1]["model_source"]) == ("opus", "cli")


def test_codex_cost_counts_and_a_hard_budget_stops_on_it(lane):
    lane.setup({"defaults": {"run_budget_usd": 1.0, "run_budget_hard_usd": 5.0}})
    big = {"input_tokens": 1_000_000, "cached_input_tokens": 0, "output_tokens": 0}  # $8 at the price row
    lane.script({KEY: [{"exit": 0, "result_raw": "not json", "usage": big}, CLAUDE_DONE]})
    assert lane.review() == "stopped"

    assert 8.0 <= lane.run.refresh()["spend_usd"] < 8.5
    assert lane.fallbacks() == [("codex", "claude", "failed")]
    assert [e["kind"] for e in lane.events("hitl_raised")] == ["budget_exceeded"]
    assert lane.calls("claude") == []  # the fallback was held back by the budget it was spent against


def test_pr_body_review_line_in_each_case(lane):
    lane.script({KEY: [CLAUDE_DONE]})
    assert lane.review() == "done"
    body = render_pr_body(lane.run, cfg=lane.cfg)
    assert "## Review\n\n`review/branch_review`: codex (gpt-5-codex), cross-model\n" in body

    lane.run = lane.flow.new_run()
    lane.script({KEY: [CODEX_FAILS, CLAUDE_DONE]})
    assert lane.review() == "done"
    body = render_pr_body(lane.run, cfg=lane.cfg)
    assert ": claude (" in body and "single-model: codex failed (exit 1, no valid result)" in body

    lane.setup(own_agent=False)  # no step sets `agent:`
    lane.script({KEY: [CLAUDE_DONE]})
    assert lane.review() == "done"
    assert "## Review" not in render_pr_body(lane.run, cfg=lane.cfg)
