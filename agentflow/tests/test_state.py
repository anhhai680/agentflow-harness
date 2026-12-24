from __future__ import annotations

import ast
import copy
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agentflow import pack, speculation
from agentflow.events import EventError, EventLog, RunLock, lock_state
from agentflow.flow import _human_errors, main
from agentflow.state import (
    CODE_MAP_MAX,
    REQUIRED,
    RUN_FACTS_MAX,
    Run,
    RunNotFound,
    display_status,
    find_run,
    initial_state,
    list_runs,
    reduce,
    replay,
    runs_root,
    slugify,
    speculating,
    workspaces_root,
)


def state_json(run: Run) -> dict:
    return json.loads((run.dir / "state.json").read_text(encoding="utf-8"))


def script(run: Run) -> None:
    """A run that goes through a phase: steps, an agent call, a gate, a result, the approval ask."""
    run.emit("phase_started", phase="plan", start_sha="abc123")
    run.emit("step_started", key="plan/writing-plans", phase="plan", agent="claude", model="opus", model_source="phase")
    run.emit("agent_started", agent="claude", pid=4242, model="opus", effort="medium", step="plan/writing-plans",
             session_id=None, sizing=True)
    run.emit("agent_session", key="plan/writing-plans", pid=4242, session_id="s-1", model="opus")
    run.emit("agent_turn", session_id="s-1", tokens=1000, context_pct=12.5, cost=0.0, last_tool="Read")
    run.emit("gate_result", key="plan/writing-plans", gate="floor", passed=True, skipped=False, log="g.log")
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=0.75)
    run.emit("step_finished", key="plan/writing-plans", status="done", summary="plan written")
    run.emit("some_future_event", payload={"x": 1})
    run.emit("phase_approval_raised", phase="plan", round=0)


def test_state_matches_replay(run):
    script(run)
    on_disk = state_json(run)
    assert on_disk == replay(run.events.read())
    assert on_disk == run.state
    assert on_disk["status"] == "awaiting_approval"
    assert on_disk["waiting"]["kind"] == "phase_approval"
    assert on_disk["waiting"]["key"] == "plan_approved"
    assert on_disk["spend_usd"] == 0.75
    assert on_disk["phases"]["plan"]["status"] == "awaiting_approval"
    assert on_disk["steps"]["plan/writing-plans"]["status"] == "done"
    assert on_disk["steps"]["plan/writing-plans"]["result"] == "plan written"
    assert on_disk["steps"]["plan/writing-plans"]["session_id"] == "s-1"
    assert on_disk["gates"]["plan/writing-plans"][0]["gate"] == "floor"
    assert on_disk["last_seq"] == len(run.events.read())


def test_unknown_events_are_kept_and_ignored(run):
    before = copy.deepcopy(run.state)
    run.emit("some_future_event", payload={"x": 1})
    assert run.events.read()[-1]["type"] == "some_future_event"
    after = dict(run.state)
    assert after.pop("last_seq") == before["last_seq"] + 1
    after.pop("updated_at")
    before.pop("last_seq")
    before.pop("updated_at")
    assert after == before


def test_reduce_is_pure():
    state = initial_state()
    event = {"seq": 1, "ts": "2026-10-29T10:00:00.000+00:00", "type": "run_started", "pipeline": "feature",
             "params": {"module": "crm"}, "run_id": "r1", "budget_usd": 25}
    snapshot = copy.deepcopy(state)
    out = reduce(state, event)
    assert state == snapshot
    assert out is not state
    assert out["pipeline"] == "feature" and out["params"] == {"module": "crm"} and out["status"] == "running"
    assert reduce(state, event) == out


def test_the_soft_budget_is_carried_by_run_started_and_run_updated():
    state = initial_state()
    assert state["soft_budget_usd"] is None
    started = {"seq": 1, "ts": "2026-10-29T10:00:00.000+00:00", "type": "run_started", "pipeline": "feature",
               "params": {}, "run_id": "r1", "budget_usd": 65, "soft_budget_usd": 25}
    state = reduce(state, started)
    assert (state["budget_usd"], state["soft_budget_usd"]) == (65, 25)
    state = reduce(state, {"seq": 2, "ts": started["ts"], "type": "run_updated", "soft_budget_usd": 31.5})
    assert (state["budget_usd"], state["soft_budget_usd"]) == (65, 31.5)
    old = reduce(initial_state(), {**started, "soft_budget_usd": None})  # a run started before the soft budget
    assert (old["budget_usd"], old["soft_budget_usd"]) == (65, None)


def test_status_spend_shows_the_soft_and_the_hard_budget():
    from agentflow.views_cli import _spend

    state = {"budget_usd": 65, "soft_budget_usd": 25, "spend_usd": 1.0, "agents": {}}
    assert _spend(state) == "$1.00 / $25.00 · $65.00"


def test_agent_rows(run):
    run.emit("step_started", key="build/task", phase="build")
    run.emit("agent_started", agent="claude", pid=77, model="sonnet", effort="medium", step="build/task",
             session_id=None, sizing=True)
    (key, row), = run.state["agents"].items()
    assert key == "77"
    assert row["status"] == "sizing" and row["effort"] == "medium" and row["pid"] == 77
    run.emit("agent_session", key="build/task", pid=77, session_id="s-9", model="sonnet")
    assert list(run.state["agents"]) == ["s-9"]
    run.emit("effort_changed", **{"from": "medium", "to": "high", "reason": "large task"})
    row = run.state["agents"]["s-9"]
    assert row["effort"] == "high" and row["effort_changed"] == "up"
    assert run.state["steps"]["build/task"]["effort"] == "high"
    assert run.state["steps"]["build/task"]["effort_changed"] == "up"
    assert run.state["effort_changes"][0]["to"] == "high"
    run.emit("agent_turn", session_id="s-9", tokens=5, context_pct=40.0, cost=0.1, last_tool="Edit")
    assert run.state["agents"]["s-9"]["context_pct"] == 40.0
    assert run.state["agents"]["s-9"]["last_tool"] == "Edit"
    run.emit("agent_exited", session_id="s-9", exit_code=0, cost=1.25)
    assert run.state["agents"] == {}
    (gone,) = run.state["exited"]
    assert gone["exit_code"] == 0 and gone["session_id"] == "s-9" and gone["effort"] == "high"
    assert run.state["spend_usd"] == 1.25


def _pin(rules: bool, digest: str = "a") -> dict:
    return {"path": f"/x/brief/build-build-{digest * 12}.md", "sha256": digest * 64, "rules": rules,
            "skill": False, "files": False, "phase": "build", "role": "build"}


def _started(seq: int, pid: int, session: str | None, brief: dict | None, key: str = "build.t1") -> dict:
    return {"seq": seq, "type": "agent_started", "ts": "t", "key": key, "step": key, "pid": pid,
            "session_id": session, "brief": brief, "phase": "build", "role": "build"}


def _session(seq: int, pid: int, session: str, key: str = "build.t1") -> dict:
    return {"seq": seq, "type": "agent_session", "ts": "t", "key": key, "pid": pid, "session_id": session}


def test_a_fresh_call_that_dies_before_its_session_never_pins_the_old_session():
    # A fresh call (a rollover, a replaced brief) records a new pin, then dies before its `agent_session`: the row
    # must keep the session it had with that session's own pin, never the old session with the new pin.
    new = _pin(True, "b")
    row = replay([_started(1, 11, None, None), _session(2, 11, "SESSION-A"), _started(3, 12, None, new)])
    row = row["steps"]["build.t1"]
    assert row["session_id"] == "SESSION-A" and row["brief"] is None and row["brief_session"] == "SESSION-A"
    # Once its session is known, the new pin is the row's, bound to that session.
    row = replay([_started(1, 11, None, None), _session(2, 11, "SESSION-A"), _started(3, 12, None, new),
                  _session(4, 12, "SESSION-B")])["steps"]["build.t1"]
    assert row["session_id"] == "SESSION-B" and row["brief"] == new and row["brief_session"] == "SESSION-B"


def test_a_resumed_call_binds_the_pin_it_passes_to_the_session_it_resumes():
    old, new = _pin(True, "a"), _pin(False, "b")
    events = [_started(1, 11, None, old), _session(2, 11, "SESSION-A"), _started(3, 12, None, new),
              _started(4, 13, "SESSION-A", old)]  # the fresh call died; a restart resumed the old session
    row = replay(events)["steps"]["build.t1"]
    assert (row["session_id"], row["brief"], row["brief_session"]) == ("SESSION-A", old, "SESSION-A")
    assert "brief_pending" not in row  # the dead fresh call's pin is gone: a later session event can't promote it
    row = replay([*events, _session(5, 13, "SESSION-A")])["steps"]["build.t1"]
    assert (row["session_id"], row["brief"], row["brief_session"]) == ("SESSION-A", old, "SESSION-A")


def test_a_shared_session_carries_its_pin_to_the_next_task():
    pin = _pin(True)
    state = replay([_started(1, 11, None, pin, key="build.t1"), _session(2, 11, "S", key="build.t1"),
                    _started(3, 12, "S", pin, key="build.t2"), _session(4, 12, "S", key="build.t2")])
    for key in ("build.t1", "build.t2"):
        row = state["steps"][key]
        assert (row["session_id"], row["brief"], row["brief_session"]) == ("S", pin, "S"), key


def test_effort_down_and_refused(run):
    run.emit("step_started", key="plan/x", phase="plan")
    run.emit("agent_started", agent="claude", pid=1, model="opus", effort="medium", step="plan/x", sizing=True)
    run.emit("effort_changed", key="plan/x", **{"from": "medium", "to": "low", "reason": "tiny"})
    assert run.state["steps"]["plan/x"]["effort_changed"] == "down"
    run.emit("effort_refused", key="plan/x", requested="max", reason="not allowed")
    assert run.state["steps"]["plan/x"]["effort_refused"] == {"requested": "max", "reason": "not allowed"}


def test_agent_exit_without_session_uses_pid_row(run):
    run.emit("agent_started", agent="claude", pid=5, model="opus", effort="medium", step="plan/x", sizing=False)
    run.emit("agent_exited", session_id=None, exit_code=1, cost=0.0)
    assert run.state["agents"] == {}
    assert run.state["exited"][0]["exit_code"] == 1


def test_compaction_and_subagents_on_the_row(run):
    run.emit("agent_started", agent="claude", pid=5, model="opus", effort="medium", step="plan/x", sizing=False,
             session_id="s-2")
    run.emit("compacted", session_id="s-2", trigger="auto", pre_tokens=900)
    assert run.state["agents"]["s-2"]["status"] == "compacting"
    run.emit("agent_turn", session_id="s-2", tokens=1, context_pct=3.0, cost=0.0, last_tool=None)
    assert run.state["agents"]["s-2"]["status"] == "running"
    run.emit("subagent_started", parent_session="s-2", subagent_type="Explore", model="haiku", tool_use_id="t1")
    run.emit("subagent_finished", parent_session="s-2", subagent_type="Explore", model="haiku", tool_use_id="t1")
    (sub,) = run.state["agents"]["s-2"]["subagents"]
    assert sub["subagent_type"] == "Explore" and sub["done"] is True
    assert sub["description"] is None and sub["ok"] is None  # an older engine's events name neither
    run.emit("rolled_over", key="plan/x", session_id="s-2")
    assert run.state["steps"]["plan/x"]["rollovers"] == 1


def test_a_subagent_row_keeps_its_description_and_outcome(run):
    # the wave's dispatch check reads these rows (`waves.dispatch_violations`), also once the session has exited
    run.emit("agent_started", agent="claude", pid=5, model="opus", effort="medium", step="build/x", sizing=False,
             session_id="s-3")
    run.emit("subagent_started", parent_session="s-3", subagent_type="general-purpose", model="inherit",
             tool_use_id="t1", description="Task 2: a")
    run.emit("subagent_finished", parent_session="s-3", subagent_type="general-purpose", model="inherit",
             tool_use_id="t1", description="Task 2: a", cost_usd=0.1, ok=False)
    run.emit("agent_exited", session_id="s-3", exit_code=0, cost=0.0)
    (sub,) = run.state["exited"][-1]["subagents"]
    assert (sub["description"], sub["done"], sub["ok"]) == ("Task 2: a", True, False)


def test_context_window_is_cached_per_model(run):
    run.emit("context_window", model="opus", tokens=1000000)
    assert run.state["context_windows"] == {"opus": 1000000}


def test_the_state_keeps_the_latest_usage_window_per_window(run):
    assert run.state["usage_window"] == {} and run.state["cli_settings_ignored"] == []
    run.emit("usage_window", window="five_hour", utilization=0.31, resets_at=1000, status="allowed")
    run.emit("usage_window", window="seven_day", utilization=0.2, resets_at=9000, status="allowed")
    run.emit("usage_window", window="five_hour", utilization=0.46, resets_at=1000, status="allowed_warning", sizer=True)
    windows = run.state["usage_window"]
    assert set(windows) == {"five_hour", "seven_day"}
    assert windows["five_hour"]["utilization"] == 0.46 and windows["five_hour"]["status"] == "allowed_warning"
    assert windows["five_hour"]["resets_at"] == 1000 and windows["five_hour"]["at"]
    assert windows["seven_day"]["utilization"] == 0.2


def test_a_usage_window_without_a_window_name_is_malformed_not_fatal():
    one = reduce(initial_state(), {"type": "usage_window", "seq": 1, "utilization": 0.5})
    assert one["usage_window"] == {} and [m["type"] for m in one["malformed_events"]] == ["usage_window"]
    two = replay([{"type": "usage_window", "seq": 1, "utilization": 0.5},
                  {"type": "usage_window", "seq": 2, "window": "five_hour", "utilization": 0.5}])
    assert set(two["usage_window"]) == {"five_hour"} and len(two["malformed_events"]) == 1


def test_a_cli_setting_is_noted_once_in_the_state(run):
    run.emit("cli_setting_ignored", key="plan/x", setting="cache_ttl", agent="claude")
    run.emit("cli_setting_ignored", key="plan/y", setting="cache_ttl", agent="claude")
    run.emit("cli_setting_ignored", key="plan/y", setting="auto_memory", agent="claude")
    assert run.state["cli_settings_ignored"] == ["cache_ttl", "auto_memory"]
    assert replay(run.events.read())["cli_settings_ignored"] == ["cache_ttl", "auto_memory"]


def test_the_task_total_is_fixed_by_the_first_task_step(run):
    run.emit("phase_started", phase="build", start_sha="aaa")
    run.emit("step_started", key="build/build/task-1/implement", phase="build", task={"n": 1, "of": 4})
    run.emit("step_started", key="build/build/task-2/implement", phase="build", task={"n": 2, "of": 5})
    assert run.state["task"] == {"n": 2, "of": 5}  # the live task follows the event ...
    assert run.state["task_total"] == 4  # ... the total does not move once set
    run.emit("step_started", key="build/gates", phase="build")
    assert run.state["task"] is None and run.state["task_total"] == 4


def test_step_lifecycle(run):
    run.emit("phase_started", phase="spec", start_sha="aaa")
    run.emit("step_started", key="define/draft", phase="spec", task={"n": 2, "of": 7})
    assert run.state["phase"] == "spec" and run.state["step"] == "define/draft"
    assert run.state["task"] == {"n": 2, "of": 7}
    assert run.state["steps"]["define/draft"]["status"] == "running"
    run.emit("step_skipped", key="define/contracts", phase="spec", condition="spec_needs_api_design", reason="no routes")
    assert run.state["steps"]["define/contracts"]["status"] == "skipped"
    assert run.state["steps"]["define/contracts"]["skip_reason"] == "no routes"
    run.emit("step_retry", key="define/draft")
    assert run.state["steps"]["define/draft"]["status"] == "pending"
    run.emit("step_unchanged", step="define/draft", reason="not my concern")
    assert run.state["steps"]["define/draft"]["status"] == "unchanged"
    run.emit("permission_denied", key="define/draft", tool="Bash", input={"command": "rm"})
    run.emit("progress_not_updated", key="define/draft")
    run.emit("checkpoint_reused", key="define/draft")
    assert run.state["steps"]["define/draft"]["permission_denials"] == 1
    assert run.state["steps"]["define/draft"]["progress_not_updated"] is True
    assert run.state["steps"]["define/draft"]["checkpoint_reused"] is True
    run.emit("phase_skipped", phase="design", reason="no ui")
    assert run.state["phases"]["design"] == {"status": "skipped", "round": 0, "start_sha": None,
                                             "approval_sha": None, "skip_reason": "no ui"}
    run.emit("footer_mismatch", expected="plan", got="design")
    assert run.state["footer_mismatches"] == [{"phase": "spec", "expected": "plan", "got": "design"}]
    run.emit("review_result", key="build/task-1/review", verdict="approve", findings=[])
    assert run.state["reviews"]["build/task-1/review"]["verdict"] == "approve"
    run.emit("pr_opened", url="https://example.test/pr/1")
    assert run.state["pr_url"] == "https://example.test/pr/1"
    run.emit("run_updated", branch="flow/feature/crm", worktree="/w/x", base_sha="abc")
    assert run.state["branch"] == "flow/feature/crm" and run.state["worktree"] == "/w/x"
    assert run.state["base_sha"] == "abc"


def test_task_is_cleared_when_a_non_task_step_starts(run):
    run.emit("step_started", key="build/implement/task-1/implement", phase="build", task={"n": 1, "of": 3})
    run.emit("step_started", key="build/finish", phase="build")
    assert run.state["task"] is None


def test_run_control_events(run):
    run.emit("run_paused")
    assert run.state["status"] == "paused"
    run.emit("run_resumed")
    assert run.state["status"] == "running"
    run.emit("phase_approval_raised", phase="plan", round=0)
    run.emit("run_paused")
    run.emit("run_resumed")
    assert run.state["status"] == "awaiting_approval"
    run.emit("hitl_reminded", key="plan_approved")
    assert run.state["waiting"]["reminded"] == 1
    run.emit("run_failed", reason="budget")
    assert run.state["status"] == "failed" and run.state["failure"] == "budget"
    run.emit("run_cancelled")
    assert run.state["status"] == "cancelled"
    run.emit("run_finished")
    assert run.state["status"] == "done"


def test_hitl_events(run):
    run.emit("step_started", key="plan/grill", phase="plan")
    run.emit("hitl_raised", kind="needs_human", key="plan/grill", phase="plan", summary="need a call",
             questions=[{"id": "q1", "question": "?"}])
    assert run.state["status"] == "waiting_human"
    assert run.state["waiting"]["questions"] == [{"id": "q1", "question": "?"}]
    assert run.state["steps"]["plan/grill"]["status"] == "waiting_human"
    run.emit("hitl_answered", key="plan/grill", by="me", answers={"q1": "A"})
    assert run.state["status"] == "running" and run.state["waiting"] is None
    assert run.state["steps"]["plan/grill"]["status"] == "running"
    run.emit("hitl_raised", kind="checkpoint", key="plan/doubt_offer", phase="plan", summary="", questions=[])
    run.emit("checkpoint_cleared", key="plan/doubt_offer", by="me")
    assert run.state["waiting"] is None and run.state["status"] == "running"


def test_phase_approval_and_rejection_events(run):
    run.emit("phase_started", phase="plan", start_sha="s0")
    run.emit("step_started", key="plan/a", phase="plan")
    run.emit("step_started", key="spec/b", phase="spec")
    run.emit("phase_approval_raised", phase="plan", round=0, sha="s1")
    assert run.state["phases"]["plan"]["approval_sha"] == "s1"
    run.emit("phase_rejected", phase="plan", round=1, note="split task 3", by="me")
    assert run.state["status"] == "refining"
    assert run.state["refine"] == {"phase": "plan", "round": 1, "note": "split task 3"}
    assert run.state["steps"]["plan/a"]["status"] == "refine_pending"
    assert run.state["steps"]["plan/a"]["round"] == 1
    assert run.state["steps"]["spec/b"]["status"] == "running"
    assert run.state["phases"]["plan"]["status"] == "refining" and run.state["phases"]["plan"]["round"] == 1
    run.emit("phase_approval_raised", phase="plan", round=1, sha="s2")
    assert run.state["refine"] is None and run.state["status"] == "awaiting_approval"
    run.emit("phase_approved", phase="plan", by="me")
    assert run.state["status"] == "running" and run.state["waiting"] is None
    assert run.state["phases"]["plan"]["status"] == "approved"
    assert run.state["phases"]["plan"]["approval_sha"] == "s2"


def test_an_approval_by_the_runner_ends_the_phase_refine_round(run):
    run.emit("phase_started", phase="verify", start_sha="s0")
    run.emit("phase_rejected", phase="verify", round=1, note="fix it", by="runner")
    assert run.state["refine"]["phase"] == "verify" and run.state["status"] == "refining"
    run.emit("phase_approved", phase="verify", by="runner", sha="s1")  # no approval was raised: the runner settled it
    assert run.state["refine"] is None and run.state["status"] == "running"


def test_approving_another_phase_keeps_a_refine_round(run):
    run.emit("phase_rejected", phase="build", round=1, note="redo", by="me")
    run.emit("phase_approved", phase="plan", by="me")
    assert run.state["refine"]["phase"] == "build"


BASIS = {"docs/specs/SPEC-crm.md": "a" * 64}


def start_speculating(run):
    run.emit("phase_started", phase="define", start_sha="s0")
    run.emit("phase_approval_raised", phase="define", round=0, sha="s1")
    run.emit("speculation_started", phase="plan", after="define", basis=BASIS, sha="s1")


def test_a_reconcile_round_of_another_phase_keeps_the_pending_approval(run):
    start_speculating(run)
    run.emit("step_started", key="plan/plan", phase="plan")
    run.emit("phase_rejected", phase="plan", round=1, note="fix it", by="runner", kind="reconcile")
    assert run.state["waiting"]["key"] == "define_approved" and run.state["status"] == "awaiting_approval"
    assert run.state["refine"]["phase"] == "plan" and run.state["refine"]["kind"] == "reconcile"
    assert run.state["steps"]["plan/plan"]["status"] == "refine_pending"
    assert run.state["phases"]["plan"]["status"] == "refining"


def test_a_refine_round_of_another_phase_keeps_the_queue(run):
    start_speculating(run)
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    run.emit("phase_rejected", phase="plan", round=1, note="redo", by="runner")
    assert run.state["waiting"]["key"] == "define_approved"
    assert [w["key"] for w in run.state["waiting_queue"]] == ["plan/plan"]
    assert run.state["status"] == "awaiting_approval"


def test_a_speculative_stop_is_queued_behind_the_approval_and_marked(run):
    start_speculating(run)
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    assert run.state["waiting"]["key"] == "define_approved"
    assert run.state["waiting_queue"][0]["speculative"] is True


def test_a_rejection_of_the_waiting_phase_drops_speculative_stops(run):
    start_speculating(run)
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    assert [w["key"] for w in run.state["waiting_queue"]] == ["plan/plan"]
    assert run.state["steps"]["plan/plan"]["status"] == "waiting_human"
    run.emit("phase_rejected", phase="define", round=1, note="more", by="me")
    assert run.state["waiting"] is None and run.state["waiting_queue"] == []
    assert run.state["status"] == "refining" and run.state["refine"]["phase"] == "define"
    assert (run.state["steps"]["plan/plan"]["status"], run.state["steps"]["plan/plan"]["session_id"]) == ("pending", None)


def test_a_rejection_keeps_the_queued_stops_that_are_not_speculative(run):
    start_speculating(run)
    run.emit("hitl_raised", kind="needs_human", key="define/q", phase="define", summary="q", questions=[])
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    run.emit("phase_rejected", phase="define", round=1, note="more", by="me")
    assert run.state["waiting"]["key"] == "define/q" and run.state["waiting_queue"] == []


def test_approving_while_another_phase_refines_leaves_it_refining(run):
    start_speculating(run)
    run.emit("phase_rejected", phase="plan", round=1, note="redo", by="runner", kind="replan")
    run.emit("phase_approved", phase="define", by="me")
    assert run.state["waiting"] is None and run.state["status"] == "refining"
    assert run.state["refine"]["phase"] == "plan"


def test_a_rejection_of_the_waiting_phase_keeps_the_walked_phase_s_round_for_its_next_raise(run):
    start_speculating(run)
    run.emit("phase_rejected", phase="plan", round=1, note="re-plan", by="runner", kind="replan")
    run.emit("phase_rejected", phase="define", round=1, note="more", by="me")
    assert run.state["refine"]["phase"] == "define"
    run.emit("phase_approval_raised", phase="define", round=1, sha="s2")
    assert (run.state["refine"]["phase"], run.state["refine"]["kind"]) == ("plan", "replan")
    assert run.state["status"] == "awaiting_approval" and "refine_stash" not in run.state
    run.emit("phase_approved", phase="define", by="me")
    assert run.state["status"] == "refining" and run.state["refine"]["phase"] == "plan"


def test_a_kept_round_is_not_given_back_once_its_phase_left_it(run):
    start_speculating(run)
    run.emit("phase_rejected", phase="plan", round=1, note="re-plan", by="runner", kind="replan")
    run.emit("phase_rejected", phase="define", round=1, note="more", by="me")
    run.emit("phase_approved", phase="plan", by="runner")  # plan is no longer refining
    run.emit("phase_approval_raised", phase="define", round=1, sha="s2")
    assert run.state["refine"] is None


def test_a_rejection_with_no_other_round_keeps_nothing(run):
    start_speculating(run)
    run.emit("phase_rejected", phase="define", round=1, note="more", by="me")
    assert "refine_stash" not in run.state
    run.emit("phase_approval_raised", phase="define", round=1, sha="s2")
    assert run.state["refine"] is None


def test_approving_with_nothing_refining_runs_as_before(run):
    start_speculating(run)
    run.emit("phase_approved", phase="define", by="me")
    assert run.state["status"] == "running"


def test_a_hold_given_while_the_walked_phase_refines_is_kept(run):  # Ruling X
    start_speculating(run)
    run.emit("phase_rejected", phase="plan", round=1, note="fix", by="runner", kind="reconcile")
    run.emit("phase_approved", phase="define", by="me")
    run.emit("phase_ready", phase="define", by="me")  # `approve --hold`
    assert run.state["ready"]["phase"] == "define" and run.state["status"] == "ready"
    assert speculation.cut(run.state, "define") == "ready"  # the walk yields at its next step boundary
    run.emit("run_resumed", by="me")
    assert run.state["ready"] is None and run.state["status"] == "refining"  # the round goes on once a person continues


def test_a_hold_given_while_a_speculative_stop_waits_is_kept_until_it_clears(run):  # Ruling X
    start_speculating(run)
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    run.emit("phase_approved", phase="define", by="me")
    run.emit("phase_ready", phase="define", by="me")
    assert run.state["waiting"]["key"] == "plan/plan" and run.state["status"] == "waiting_human"  # the stop comes first
    assert run.state["ready"]["phase"] == "define" and speculation.cut(run.state, "define") == "ready"
    run.emit("hitl_answered", key="plan/plan", by="me", answers={})
    assert run.state["waiting"] is None and run.state["status"] == "ready"  # then the run rests, as the person held it


def test_a_hold_after_the_walk_ended_with_its_stop_queued_is_kept(run):  # Ruling X
    start_speculating(run)
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    run.emit("speculation_ended", phase="plan", outcome="stopped")
    run.emit("phase_approved", phase="define", by="me")
    run.emit("phase_ready", phase="define", by="me")
    assert run.state["ready"]["phase"] == "define" and run.state["status"] == "waiting_human"
    run.emit("hitl_approved", key="plan/plan", by="me", kind="needs_human", summary="q")
    assert run.state["status"] == "ready"


def test_a_hold_with_a_queued_wait_and_no_speculation_is_dropped_as_before(run):  # Ruling X: off means today
    run.emit("phase_started", phase="define", start_sha="s0")
    run.emit("hitl_raised", kind="needs_human", key="define/q", phase="define", summary="q", questions=[])
    run.emit("phase_approval_raised", phase="define", round=0, sha="s1")
    run.emit("hitl_raised", kind="needs_human", key="define/r", phase="define", summary="r", questions=[])
    run.emit("phase_approved", phase="define", by="me")
    run.emit("phase_ready", phase="define", by="me")
    assert run.state["ready"] is None and run.state["status"] == "waiting_human"
    run.emit("hitl_answered", key="define/r", by="me", answers={})
    assert run.state["status"] == "running" and run.state["ready"] is None


def test_approving_while_the_walked_phase_refines_and_its_stop_waits_shows_the_stop(run):  # Task 2 (deferred)
    start_speculating(run)
    run.emit("phase_rejected", phase="plan", round=1, note="fix", by="runner", kind="reconcile")
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="q", questions=[], speculative=True)
    run.emit("phase_approved", phase="define", by="me")
    assert run.state["waiting"]["key"] == "plan/plan" and run.state["status"] == "waiting_human"
    assert run.state["refine"]["phase"] == "plan"


def test_speculation_events_set_and_clear_the_record(run):
    assert run.state.get("speculation") is None and speculating(run.state) is None
    start_speculating(run)
    record = run.state["speculation"]
    assert record == {"phase": "plan", "after": "define", "basis": BASIS, "sha": "s1", "since": record["since"]}
    assert speculating(run.state) is record
    run.emit("phase_approved", phase="define", by="me")
    assert speculating(run.state) is None  # the approval is no longer the wait
    run.emit("speculation_ended", phase="plan", outcome="approved")
    assert run.state["speculation"] is None


def test_a_speculation_record_without_its_approval_is_not_speculating(run):
    run.emit("phase_started", phase="define", start_sha="s0")
    run.emit("speculation_started", phase="plan", after="define", basis=BASIS, sha="s1")
    assert speculating(run.state) is None  # nothing waits
    run.emit("phase_approval_raised", phase="spec", round=0)
    assert speculating(run.state) is None  # another phase's approval


def test_speculation_events_need_their_fields(run):
    with pytest.raises(EventError):
        run.emit("speculation_started", phase="plan", after="define")
    with pytest.raises(EventError):
        run.emit("speculation_ended", phase="plan")


def test_stalled_lock(run):
    assert lock_state(run.dir) == "idle"
    RunLock(run.dir).path.write_text("999999", encoding="utf-8")
    assert lock_state(run.dir) == "stalled"
    assert display_status(run) == "stalled"
    run.emit("phase_approval_raised", phase="plan", round=0)
    assert display_status(run) == "awaiting_approval"


def test_live_lock_shows_the_state_status(run):
    lock = RunLock(run.dir)
    assert lock.acquire()
    assert lock_state(run.dir) == "live"
    assert display_status(run) == "running"
    lock.release()
    assert lock_state(run.dir) == "idle"


def test_second_runner_refused(run):
    first = RunLock(run.dir)
    assert first.acquire() and not RunLock(run.dir).acquire()
    first.release()
    assert RunLock(run.dir).acquire()


def test_dead_pid_lock_is_reclaimed(run):
    RunLock(run.dir).path.write_text("999999", encoding="utf-8")
    lock = RunLock(run.dir)
    assert lock.acquire()
    assert lock.path.read_text(encoding="utf-8") == str(os.getpid())


def test_release_leaves_a_lock_it_does_not_own(run):
    RunLock(run.dir).path.write_text("999999", encoding="utf-8")
    RunLock(run.dir).release()
    assert RunLock(run.dir).path.exists()


def test_event_log_numbers_events_and_keeps_nfc(tmp_path):
    log = EventLog(tmp_path / "e" / "events.jsonl")
    nfd = "Có luu token"  # decomposed accent
    first = log.append("a", note=nfd)
    second = log.append("b", by="me", n=2)
    assert (first["seq"], second["seq"]) == (1, 2)
    assert first["ts"].endswith("+00:00") and first["by"] == "runner" and second["by"] == "me"
    assert log.read()[0]["note"] == "Có luu token"
    assert [e["type"] for e in log.read(after_seq=1)] == ["b"]
    assert log.last_seq() == 2
    with pytest.raises(ValueError):
        log.append("c", seq=9)


def test_event_log_survives_a_torn_last_line(tmp_path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    log.append("a")
    with path.open("a", encoding="utf-8") as out:
        out.write('{"seq": 2, "ty')
    assert [e["seq"] for e in log.read()] == [1]
    third = log.append("b")
    assert third["seq"] == 2
    assert [e["type"] for e in log.read()] == ["a", "b"]


def test_follow_yields_new_events_until_stop(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    log.append("a")
    log.append("b")
    seen: list[str] = []
    state = {"calls": 0}

    def stop() -> bool:
        state["calls"] += 1
        if state["calls"] == 2:
            log.append("c")
        return state["calls"] >= 3

    for event in log.follow(after_seq=1, stop=stop, poll_s=0.01):
        seen.append(event["type"])
    assert seen == ["b", "c"]


def test_two_writers_never_reuse_a_seq(run, repo):
    other = Run.load(repo, run.id)
    run.emit("a_event")
    other.emit("b_event")
    run.emit("c_event")
    seqs = [e["seq"] for e in run.events.read()]
    assert seqs == sorted(set(seqs))
    assert state_json(run) == replay(run.events.read())
    assert run.state["last_seq"] == seqs[-1]


def test_load_catches_up_when_state_json_is_behind(run, repo):
    run.emit("phase_started", phase="plan", start_sha="a")
    (run.dir / "state.json").write_text(json.dumps(replay(run.events.read()[:1])), encoding="utf-8")
    loaded = Run.load(repo, run.id)
    assert loaded.state["phase"] == "plan"
    assert state_json(loaded) == replay(loaded.events.read())


def test_load_survives_a_deleted_state_json(run, repo):
    run.emit("phase_started", phase="plan", start_sha="a")
    (run.dir / "state.json").unlink()
    assert Run.load(repo, run.id).state == run.state


def test_load_unknown_run(repo):
    with pytest.raises(RunNotFound):
        Run.load(repo, "nope")


def test_run_create_and_paths(run, repo, cfg):
    assert run.id.endswith("-feature-crm")
    assert run.dir == runs_root(repo) / run.id
    assert runs_root(repo) == pack.state_dir(repo) / "runs" and not runs_root(repo).is_relative_to(repo.resolve())
    started = run.events.read()[0]
    assert started["type"] == "run_started" and started["params"] == {"module": "crm"}
    assert run.state["run_id"] == run.id and run.state["budget_usd"] == cfg.defaults.run_budget_hard_usd
    assert run.state["soft_budget_usd"] == cfg.defaults.run_budget_usd
    assert (started["budget_usd"], started["soft_budget_usd"]) == (cfg.defaults.run_budget_hard_usd,
                                                                   cfg.defaults.run_budget_usd)
    assert run.state["pipeline"] == "feature"
    key = "build/implement/task-3/implement"
    assert run.result_path(key) == run.dir / "results" / "build__implement__task-3__implement.json"
    assert run.inbox_path(key) == run.dir / "inbox" / "build__implement__task-3__implement.md"
    assert run.transcript_path(key, 2) == run.dir / "transcripts" / "build__implement__task-3__implement.2.jsonl"
    assert run.gate_log_dir(key) == run.dir / "gates" / "build__implement__task-3__implement"
    assert run.refine_note_path("plan", 1) == run.dir / "refine" / "plan-1.md"
    assert run.questions_path() == run.dir / "questions.md"
    assert run.progress_path() == run.agent_dir / "progress.md"  # the agent's notes live in its workspace
    assert run.agent_dir == workspaces_root(repo) / run.id == pack.state_dir(repo) / "workspaces" / run.id
    assert run.agent_result_path(key) == run.agent_dir / "out" / "build__implement__task-3__implement.json"
    assert run.handoff_path() == run.dir / "handoff.md"
    assert run.dir.is_absolute()


def test_run_create_rejects_unknown_pipeline_and_avoids_id_clashes(repo, cfg):
    with pytest.raises(ValueError):
        Run.create(cfg, repo, "nonsense", {})
    one = Run.create(cfg, repo, "feature", {"module": "crm"})
    two = Run.create(cfg, repo, "feature", {"module": "crm"})
    assert one.id != two.id and two.id.endswith("-2")


def test_slugify():
    assert slugify("Hỏi trợ lý: đăng nhập!") == "hoi-tro-ly-dang-nhap"
    assert slugify("Đơn hàng") == "don-hang"
    assert len(slugify("x" * 100)) == 40
    assert slugify("???") == ""


def test_run_id_slug_comes_from_params(repo, cfg):
    topic = Run.create(cfg, repo, "design", {"topic": "Tách nhóm đơn hàng"})
    bug = Run.create(cfg, repo, "bug", {"issue": 42})
    assert topic.id.endswith("-design-tach-nhom-don-hang")
    assert bug.id.endswith("-bug-42")


def test_list_runs_and_find_run(repo, cfg):
    assert list_runs(repo) == []
    first = Run.create(cfg, repo, "feature", {"module": "crm"})
    second = Run.create(cfg, repo, "bug", {"issue": 7})
    (runs_root(repo) / "stray").mkdir()
    assert {r.id for r in list_runs(repo)} == {first.id, second.id}
    assert find_run(repo, first.id).id == first.id
    assert find_run(repo, "-bug-7").id == second.id
    with pytest.raises(RunNotFound):
        find_run(repo, "missing")
    with pytest.raises(RunNotFound):
        find_run(repo, "-")


def test_status_cli(repo, cfg, capsys):
    assert main(["status"]) == 0
    assert "No runs" in capsys.readouterr().out
    one = Run.create(cfg, repo, "feature", {"module": "crm"})
    one.emit("phase_started", phase="build", start_sha="a")
    one.emit("step_started", key="build/tdd", phase="build")
    one.emit("agent_exited", session_id=None, exit_code=0, cost=3.1)
    two = Run.create(cfg, repo, "bug", {"issue": 9})
    two.emit("phase_approval_raised", phase="debug", round=0)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    rows = [line for line in out.splitlines() if one.id in line or two.id in line]
    assert len(rows) == 2
    row_one = next(r for r in rows if one.id in r)
    # `running` with no runner holding the lock is shown as `stalled`
    assert "build" in row_one and "build/tdd" in row_one and "stalled" in row_one and "$3.10" in row_one
    row_two = next(r for r in rows if two.id in r)
    assert "debug" in row_two or "awaiting_approval" in row_two
    assert "awaiting_approval" in row_two


def test_status_cli_single_run_and_missing(repo, cfg, capsys):
    one = Run.create(cfg, repo, "feature", {"module": "crm"})
    one.emit("phase_approval_raised", phase="plan", round=0)
    assert main(["status", "feature-crm"]) == 0
    out = capsys.readouterr().out
    assert one.id in out and "plan_approved" in out
    assert main(["status", "no-such-run"]) == 1
    assert "no run matches" in capsys.readouterr().out


def test_state_module_does_not_write_outside_the_run_dir(run, repo):
    run.emit("step_started", key="plan/a", phase="plan")
    names = sorted(p.name for p in run.dir.iterdir())
    assert "state.json" in names and "events.jsonl" in names
    assert not any(Path(p).suffix == ".tmp" for p in names)


# ------------------------------------------------------------------ fix round 1


def test_stray_events_do_not_clear_a_phase_approval(run):
    run.emit("phase_approval_raised", phase="plan", round=0)
    before = copy.deepcopy(run.state["waiting"])
    run.emit("hitl_answered", key="build/x", by="me", answers={})
    run.emit("hitl_answered", key="plan_approved", by="me", answers={})
    run.emit("hitl_answered", by="me", answers={})
    run.emit("checkpoint_cleared", key="plan_approved", by="me")
    run.emit("checkpoint_cleared", key="build/x", by="me")
    assert run.state["waiting"] == before
    assert run.state["status"] == "awaiting_approval"
    run.emit("phase_approved", phase="plan", by="me")
    assert run.state["waiting"] is None and run.state["status"] == "running"


def test_hitl_raised_does_not_replace_a_pending_approval(run):
    run.emit("phase_approval_raised", phase="plan", round=0)
    run.emit("hitl_raised", kind="needs_human", key="build/x", phase="build", summary="late question",
             questions=[{"id": "q1", "question": "?"}])
    assert run.state["waiting"]["kind"] == "phase_approval"
    assert run.state["status"] == "awaiting_approval"
    assert [w["key"] for w in run.state["waiting_queue"]] == ["build/x"]
    assert state_json(run) == replay(run.events.read())
    run.emit("phase_approved", phase="plan", by="me")
    assert run.state["waiting"]["key"] == "build/x" and run.state["waiting"]["questions"][0]["id"] == "q1"
    assert run.state["status"] == "waiting_human" and run.state["waiting_queue"] == []


def test_queued_wait_is_promoted_after_a_rejection_too(run):
    run.emit("phase_approval_raised", phase="plan", round=0)
    run.emit("hitl_raised", kind="checkpoint", key="build/x", phase="build", summary="", questions=[])
    run.emit("phase_rejected", phase="plan", round=1, note="redo", by="me")
    assert run.state["refine"]["round"] == 1
    assert run.state["waiting"]["key"] == "build/x" and run.state["waiting_queue"] == []


def test_empty_lock_with_a_fresh_mtime_is_live(run):
    lock = RunLock(run.dir)
    lock.path.write_text("", encoding="utf-8")
    assert lock_state(run.dir) == "live"
    assert not RunLock(run.dir).acquire()
    assert lock.path.read_text(encoding="utf-8") == ""


def test_empty_lock_that_is_old_is_stalled_and_reclaimed(run):
    lock = RunLock(run.dir)
    lock.path.write_text("not a pid", encoding="utf-8")
    old = time.time() - 60
    os.utime(lock.path, (old, old))
    assert lock_state(run.dir) == "stalled"
    assert RunLock(run.dir).acquire()
    assert lock.path.read_text(encoding="utf-8") == str(os.getpid())


def test_a_new_lock_never_exists_without_its_pid(run, monkeypatch):
    seen: list[str] = []
    real_link = os.link

    def spying_link(src, dst, *args, **kwargs):
        seen.append(Path(src).read_text(encoding="utf-8"))
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "link", spying_link)
    assert RunLock(run.dir).acquire()
    assert seen == [str(os.getpid())]
    assert sorted(p.name for p in run.dir.glob("runner.lock*") if p.suffix == ".tmp") == []


def test_threads_racing_for_the_lock_have_one_winner(run):
    results: list[bool] = []
    barrier = threading.Barrier(8)

    def contend() -> None:
        barrier.wait()
        results.append(RunLock(run.dir).acquire())

    threads = [threading.Thread(target=contend) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1 and len(results) == 8


def test_processes_racing_for_the_lock_have_one_winner(run):
    root = Path(__file__).resolve().parents[2]
    code = (
        "import sys, time\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        "from pathlib import Path\n"
        "from agentflow.events import RunLock\n"
        "while time.time() < float(sys.argv[2]):\n"
        "    pass\n"
        "print(RunLock(Path(sys.argv[1])).acquire(), flush=True)\n"
        "time.sleep(1.5)\n"
    )
    start = time.time() + 1.0
    procs = [subprocess.Popen([sys.executable, "-c", code, str(run.dir), str(start)], stdout=subprocess.PIPE, text=True)
             for _ in range(6)]
    outs = [p.communicate()[0].strip() for p in procs]
    assert outs.count("True") == 1 and outs.count("False") == 5


def test_emit_rejects_a_malformed_event_and_writes_nothing(run):
    before_events = run.events.read()
    before_state = copy.deepcopy(run.state)
    before_file = (run.dir / "state.json").read_text(encoding="utf-8")
    with pytest.raises(EventError) as err:
        run.emit("step_finished", status="done")
    assert "step_finished" in str(err.value) and "key" in str(err.value)
    assert run.events.read() == before_events
    assert run.state == before_state
    assert (run.dir / "state.json").read_text(encoding="utf-8") == before_file
    with pytest.raises(EventError, match="key.*step|step.*key"):
        run.emit("step_skipped", reason="x")
    with pytest.raises(EventError, match="context_window"):
        run.emit("context_window", model="opus", tokens="lots")
    with pytest.raises(EventError, match="phase"):
        run.emit("phase_started", phase=["plan"])
    assert run.events.read() == before_events
    run.emit("step_started", key="plan/a", phase="plan")  # the run still works
    assert run.state["step"] == "plan/a"


def test_reduce_skips_a_malformed_event_and_lists_it():
    good = {"seq": 1, "ts": "t1", "type": "run_started", "pipeline": "feature", "params": {}, "run_id": "r"}
    bad = {"seq": 2, "ts": "t2", "type": "step_finished", "status": "done"}
    after = {"seq": 3, "ts": "t3", "type": "phase_started", "phase": "plan"}
    state = replay([good, bad, after])
    assert state["phase"] == "plan" and state["last_seq"] == 3 and state["steps"] == {}
    (entry,) = state["malformed_events"]
    assert entry["seq"] == 2 and entry["type"] == "step_finished" and "key" in entry["error"]
    one = reduce(initial_state(), bad)
    assert one["malformed_events"][0]["seq"] == 2 and one["last_seq"] == 2


def test_a_hand_edited_bad_line_does_not_brick_loading(run, repo):
    with run.events.path.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"seq": 2, "ts": "t", "type": "step_finished", "by": "hand", "status": "done"}) + "\n")
    (run.dir / "state.json").unlink()
    loaded = Run.load(repo, run.id)
    assert [m["seq"] for m in loaded.state["malformed_events"]] == [2]
    assert [r.id for r in list_runs(repo)] == [run.id]
    loaded.emit("phase_started", phase="plan", start_sha="a")
    assert loaded.state["phase"] == "plan" and loaded.state["last_seq"] == 3
    assert state_json(loaded) == replay(loaded.events.read())


def test_event_error_is_a_human_readable_cli_error():
    assert EventError in _human_errors()


# ------------------------------------------------------------------ parking (Task 8)


def test_parked_questions_never_take_the_wait_and_stay_answerable(run):
    q = [{"id": "q1", "question": "Bao lâu?"}]
    run.emit("step_parked", kind="needs_human", key="build/b/task-1/implement", summary="one", questions=q, paths=[])
    run.emit("step_parked", kind="needs_human", key="build/b/task-2/implement", summary="two", questions=q, paths=[])
    assert run.state["waiting"] is None and run.state["status"] == "running"
    assert list(run.state["parked"]) == ["build/b/task-1/implement", "build/b/task-2/implement"]
    assert run.state["steps"]["build/b/task-1/implement"]["status"] == "parked"

    run.emit("hitl_raised", kind="needs_human", key="build/b/task-1/implement", phase="build", summary="one",
             questions=q)  # no runnable task left: the first parked question becomes the wait
    assert run.state["waiting"]["key"] == "build/b/task-1/implement"
    assert list(run.state["parked"]) == ["build/b/task-2/implement"]

    run.emit("hitl_answered", key="build/b/task-2/implement", by="me", answers={"q1": "1 giờ"})
    assert run.state["waiting"]["key"] == "build/b/task-1/implement"  # answering a parked item keeps the wait
    assert run.state["parked"] == {} and run.state["steps"]["build/b/task-2/implement"]["status"] == "running"
    run.emit("hitl_answered", key="build/b/task-1/implement", by="me", answers={"q1": "2 giờ"})
    assert run.state["waiting"] is None and run.state["status"] == "running"
    assert state_json(run) == replay(run.events.read())


PARKED = "build/build/task-1/implement"


def test_parking_a_stop_clears_its_wait_and_keeps_a_failed_row(run):
    K = PARKED
    run.emit("hitl_raised", kind="guard_violation", key=K, phase="build", summary="x", questions=[])
    run.emit("step_finished", key=K, status="failed", summary="x")
    run.emit("step_parked", kind="guard_violation", key=K, summary="x", questions=[], paths=[], shelf="abc",
             blast_radius={"blocks": [2], "continue": [3]})
    assert run.state["waiting"] is None and run.state["status"] == "running"
    assert run.state["steps"][K]["status"] == "failed" and run.state["parked"][K]["blast_radius"]["blocks"] == [2]
    run.emit("hitl_approved", key=K, kind="guard_violation", by="me", summary="x")
    assert run.state["parked"] == {} and run.state["steps"][K]["status"] == "failed"   # its restart checks the tree
    assert state_json(run) == replay(run.events.read())


def test_wave_dissolved_clears_its_wait_only(run):
    wave = "build/build/wave-1"
    run.emit("hitl_raised", kind="blocked", key=f"{wave}/implement", phase="build", summary="x", questions=[])
    run.emit("step_finished", key=f"{wave}/implement", status="failed", summary="x")
    run.emit("wave_dissolved", key=wave, wave=1, tasks=[1, 2], reason="a member stopped", shelf=None)
    assert run.state["waiting"] is None and run.state["status"] == "running"
    row = run.state["steps"][f"{wave}/implement"]
    assert row["status"] == "skipped" and row["skip_reason"] == "wave dissolved: a member stopped"
    alone = "build/build/task-2/implement"
    run.emit("hitl_raised", kind="blocked", key=alone, phase="build", summary="y", questions=[])
    run.emit("wave_dissolved", key=wave, wave=1, tasks=[1, 2], reason="again", shelf=None)
    assert run.state["waiting"]["key"] == alone  # a task's wait stays
    assert state_json(run) == replay(run.events.read())


def test_review_wave_dropped_clears_its_wait_only(run):
    wave = "build/build/wave-1"
    run.emit("hitl_raised", kind="turn_cap", key=f"{wave}/review", phase="build", summary="x", questions=[])
    run.emit("review_wave_dropped", key=wave, wave=1, reason="a reviewer stopped")
    assert run.state["waiting"] is None
    row = run.state["steps"][f"{wave}/review"]
    assert row["status"] == "skipped" and "a reviewer stopped" in row["skip_reason"]
    run.emit("hitl_raised", kind="blocked", key=f"{wave}/implement", phase="build", summary="y", questions=[])
    run.emit("review_wave_dropped", key=wave, wave=1, reason="again")
    assert run.state["waiting"]["key"] == f"{wave}/implement"  # the implementer's wait stays
    assert state_json(run) == replay(run.events.read())


def test_a_wave_dissolved_never_clears_a_phase_approval(run):
    run.emit("phase_approval_raised", phase="build", summary="ok?")
    before = copy.deepcopy(run.state["waiting"])
    run.emit("wave_dissolved", key="build_approved", wave=1, tasks=[1], reason="r", shelf=None)  # even under the approval's key
    assert run.state["waiting"] == before and run.state["status"] == "awaiting_approval"


@pytest.mark.parametrize("etype, fields", [
    ("wave_started", {"key": "build/build/wave-1"}), ("wave_started", {"wave": 1}),
    ("scope_violation", {"key": "build/build/task-1/implement"}), ("wave_dissolved", {"key": "build/build/wave-1"}),
    ("wave_attributed", {}), ("wave_finished", {}), ("parallel_demoted", {}), ("parallel_candidates", {}),
    ("review_wave_dropped", {}),
])
def test_a_wave_event_without_its_required_fields_is_refused(run, etype, fields):
    with pytest.raises(EventError):
        run.emit(etype, **fields)


@pytest.mark.parametrize("missing", ["key", "sha", "reason"])
def test_state_requires_ci_not_watched_fields(run, missing):
    fields = {"key": "ship/ci", "sha": "a" * 40, "reason": "azure_repos"}
    del fields[missing]
    with pytest.raises(EventError, match=missing):
        run.emit("ci_not_watched", **fields)
    run.emit("ci_not_watched", key="ship/ci", sha="a" * 40, reason="azure_repos")


AZURE_CI_EVENTS = {
    "ci_queued": {"key": "ship/ci", "sha": "a" * 40, "evaluation": "e1"},
    "ci_queue_refused": {"key": "ship/ci", "sha": "a" * 40, "status": 403},
    "ci_wip_published": {"key": "ship/ci", "url": "https://dev.azure.com/o/p/_git/r/pullrequest/7"},
    "ci_policies": {"key": "ship/ci", "policies": []},
}


@pytest.mark.parametrize("etype, missing", [(etype, name) for etype, fields in AZURE_CI_EVENTS.items()
                                            for name in fields])
def test_state_requires_azure_ci_event_fields(run, etype, missing):
    fields = {name: value for name, value in AZURE_CI_EVENTS[etype].items() if name != missing}
    with pytest.raises(EventError, match=missing):
        run.emit(etype, **fields)
    run.emit(etype, **AZURE_CI_EVENTS[etype])


def test_a_notified_wait_stays_notified_and_another_keys_notice_changes_nothing(run):
    run.emit("hitl_raised", kind="blocked", key=PARKED, phase="build", summary="x", questions=[], notified=False)
    run.emit("hitl_notified", key="build/build/task-2/implement")
    assert run.state["waiting"]["notified"] is False
    run.emit("hitl_notified", key=PARKED)
    assert run.state["waiting"]["notified"] is True
    assert state_json(run) == replay(run.events.read())


def test_a_parked_stop_approved_by_its_key_is_resumable_and_keeps_another_wait(run):
    other = "build/build/task-2/implement"
    run.emit("hitl_raised", kind="blocked", key=PARKED, phase="build", summary="x", questions=[])
    run.emit("step_parked", kind="blocked", key=PARKED, summary="x", questions=[], paths=[])
    assert run.state["steps"][PARKED]["status"] == "parked"
    run.emit("hitl_raised", kind="blocked", key=other, phase="build", summary="y", questions=[])
    run.emit("hitl_approved", key=PARKED, kind="blocked", by="me", summary="x")
    assert run.state["parked"] == {} and run.state["steps"][PARKED]["status"] == "running"
    assert run.state["waiting"]["key"] == other and run.state["status"] == "waiting_human"


def test_a_promoted_wait_keeps_its_mark_and_a_failed_row_stays_failed(run):
    run.emit("step_finished", key=PARKED, status="failed", summary="x")
    run.emit("step_parked", kind="guard_violation", key=PARKED, summary="x", questions=[], paths=[])
    run.emit("hitl_raised", kind="guard_violation", key=PARKED, phase="build", summary="x", questions=[],
             promoted=True, notified=True)
    assert run.state["waiting"]["promoted"] is True and run.state["waiting"]["notified"] is True
    assert run.state["steps"][PARKED]["status"] == "failed" and run.state["parked"] == {}


def test_a_retry_drops_the_parked_entry(run):
    run.emit("hitl_raised", kind="blocked", key=PARKED, phase="build", summary="x", questions=[])
    run.emit("step_parked", kind="blocked", key=PARKED, summary="x", questions=[], paths=[])
    run.emit("step_retry", key=PARKED, by="me")
    assert run.state["parked"] == {} and run.state["waiting"] is None
    assert run.state["steps"][PARKED]["status"] == "pending"
    assert state_json(run) == replay(run.events.read())


def test_reopened_step_is_resumable_and_rejection_drops_parked(run):
    run.emit("step_finished", key="build/b/task-1/review", status="done", summary="ok")
    run.emit("step_reopened", key="build/b/task-1/review", note="re-review")
    assert run.state["steps"]["build/b/task-1/review"]["status"] == "running"
    run.emit("step_parked", kind="needs_human", key="build/b/task-2/implement", summary="", questions=[])
    run.emit("phase_rejected", phase="build", round=1, note="redo")
    assert run.state["parked"] == {}
    assert run.state["steps"]["build/b/task-2/implement"]["status"] == "refine_pending"


def test_a_scoped_rejection_refines_only_its_task(run):
    for key in ("build/setup", "build/b", "build/b/task-1/implement", "build/b/task-2/implement",
                "build/b/task-2/review", "build/b/task-20/implement"):
        run.emit("step_finished", key=key, status="done", summary="ok")
    run.emit("step_parked", kind="needs_human", key="build/b/task-2/implement", phase="build", summary="", questions=[])
    run.emit("step_parked", kind="needs_human", key="build/b/task-3/implement", phase="build", summary="", questions=[])
    run.emit("phase_rejected", phase="build", round=1, note="redo two", key="build/b/task-2/implement",
             scope="build/b/task-2")
    assert run.state["refine"] == {"phase": "build", "round": 1, "note": "redo two", "scope": "build/b/task-2"}
    steps = run.state["steps"]
    for key in ("build/b/task-2/implement", "build/b/task-2/review", "build/b"):  # and the foreach that holds it
        assert steps[key]["status"] == "refine_pending" and steps[key]["round"] == 1
    for key in ("build/setup", "build/b/task-1/implement", "build/b/task-20/implement"):
        assert steps[key]["status"] == "done"
    assert steps["build/b/task-3/implement"]["status"] == "parked"
    assert list(run.state["parked"]) == ["build/b/task-3/implement"]  # only the task's own park is dropped
    assert state_json(run) == replay(run.events.read())


def test_a_skipped_review_is_recorded_until_a_review_runs(run):
    run.emit("step_finished", key="build/b/task-1/review", status="done", summary="ok")
    run.emit("phase_rejected", phase="build", round=1, note="redo")
    run.emit("review_skipped", key="build/b/task-1/review", reason="unchanged", round=1)
    assert run.state["reviews"]["build/b/task-1/review"] == {"skipped": True, "reason": "unchanged", "round": 1}
    row = run.state["steps"]["build/b/task-1/review"]  # settled, so the round leaves nothing pending
    assert row["status"] == "skipped" and row["skip_reason"] == "unchanged"
    run.emit("review_result", key="build/b/task-1/review", round=1, findings=[], blocking=0, blocking_findings=[])
    assert "skipped" not in run.state["reviews"]["build/b/task-1/review"]


def test_status_spend_includes_a_session_still_running():
    from agentflow.views_cli import _spend

    state = {"budget_usd": 25, "spend_usd": 1.0, "agents": {"a": {"spend": 0.5}, "b": {"spend": None}}}
    assert _spend(state) == "$1.50 / $25.00"
    assert _spend({"budget_usd": None, "spend_usd": 0.0, "agents": {}}) == "$0.00"


def test_a_hold_shows_while_its_runner_lives(run):
    held = {"key": "build/impl", "reason": "usage limit", "until": "2026-10-31T09:30:00+00:00"}
    run.emit("run_held", **held)
    assert run.state["hold"] == held
    assert display_status(run) == "stalled"  # no runner: a dead runner outranks its hold
    lock = run.lock()
    assert lock.acquire()
    try:
        assert display_status(run) == "held"
        assert run.state["status"] == "running"  # so the queue keeps the run's slot
    finally:
        lock.release()


@pytest.mark.parametrize("event, data", [
    ("run_hold_ended", {"key": "build/impl"}),
    ("agent_started", {"pid": 4242, "step": "build/impl", "agent": "claude"}),  # the runner died in the hold
])
def test_a_hold_ends(run, event, data):
    run.emit("run_held", key="build/impl", reason="outage", until="2026-10-31T09:30:00+00:00")
    run.emit(event, **data)
    assert run.state["hold"] is None


def test_a_resumed_session_adds_only_its_new_cost(run):
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=2.2046758)
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=2.3711376)  # total_cost_usd spans the resumes
    assert run.state["spend_usd"] == 2.371138


def test_a_resume_covers_the_call_the_runner_never_saw_end(run):
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=2.9689066)  # the dead runner sent no exit before it
    assert run.state["spend_usd"] == 2.968907


def test_an_estimate_prices_one_call_and_a_later_report_replaces_it(run):
    run.emit("agent_exited", session_id="s-1", exit_code=1, cost=0.5, cost_estimated=True)
    run.emit("agent_exited", session_id="s-1", exit_code=1, cost=0.25, cost_estimated=True)
    assert run.state["spend_usd"] == 0.75
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=1.0)
    assert run.state["spend_usd"] == 1.0


def test_sessions_add_up_separately(run):
    run.emit("agent_exited", session_id="s-1", exit_code=0, cost=0.5)
    run.emit("agent_exited", session_id="s-2", exit_code=0, cost=0.25)
    run.emit("agent_exited", session_id=None, exit_code=1, cost=0.25, cost_estimated=True)
    assert run.state["spend_usd"] == 1.0


# --------------------------------------------------------------------------- run facts


def test_run_facts_start_empty_and_old_states_still_replay(run):
    assert initial_state()["facts"] == []
    assert run.state["facts"] == []
    assert replay([])["facts"] == []


def test_run_fact_appends_dedupes_and_keeps_the_newest(run):
    run.emit("run_fact", text="Shell sets a URL", key="build/x/resolve-1")
    run.emit("run_fact", text="second", key="build/x/resolve-1")
    assert run.state["facts"] == [{"text": "Shell sets a URL", "key": "build/x/resolve-1"},
                                  {"text": "second", "key": "build/x/resolve-1"}]
    run.emit("run_fact", text="SHELL sets a url", key="build/y/resolve-1")  # the same fact again: once, as the newest
    assert [f["text"] for f in run.state["facts"]] == ["second", "SHELL sets a url"]
    for n in range(RUN_FACTS_MAX + 3):
        run.emit("run_fact", text=f"fact {n}", key="build/x/resolve-2")
    assert [f["text"] for f in run.state["facts"]] == [f"fact {n}" for n in range(3, RUN_FACTS_MAX + 3)]
    assert state_json(run) == replay(run.events.read()) == run.state


def test_run_fact_needs_its_text_and_key(run):
    with pytest.raises(EventError):
        run.emit("run_fact", text="no key")


# --------------------------------------------------------------------------- code map


def test_code_map_starts_empty_and_old_states_still_replay(run):
    assert initial_state()["code_map"] == []
    assert run.state["code_map"] == []
    assert replay([])["code_map"] == []
    old = copy.deepcopy(run.state)
    del old["code_map"]  # a state written before the code map existed
    after = reduce(old, {"type": "code_noted", "text": "`a.py:1` f()", "key": "build/x", "seq": 99})
    assert after["code_map"] == [{"text": "`a.py:1` f()", "key": "build/x"}]


def test_code_noted_appends_dedupes_by_casefold_and_keeps_the_newest(run):
    run.emit("code_noted", text="`a.py:1` Normalise()", key="build/x")
    run.emit("code_noted", text="second", key="build/x")
    assert run.state["code_map"] == [{"text": "`a.py:1` Normalise()", "key": "build/x"},
                                     {"text": "second", "key": "build/x"}]
    run.emit("code_noted", text="`A.PY:1` normalise()", key="build/y")  # the same note in other case: once, newest
    assert [c["text"] for c in run.state["code_map"]] == ["second", "`A.PY:1` normalise()"]
    for n in range(CODE_MAP_MAX + 3):
        run.emit("code_noted", text=f"note {n}", key="build/x")
    assert [c["text"] for c in run.state["code_map"]] == [f"note {n}" for n in range(3, CODE_MAP_MAX + 3)]
    assert state_json(run) == replay(run.events.read()) == run.state


def test_code_noted_needs_its_text_and_key(run):
    with pytest.raises(EventError):
        run.emit("code_noted", text="no key")
    with pytest.raises(EventError):
        run.emit("code_noted", key="build/x")


def test_effort_decided_sets_the_level_and_marks_the_step_sized(run):
    run.emit("effort_decided", key="build/x", level="low", source="sizer", answers={}, reason="rename")
    row = run.state["steps"]["build/x"]
    assert (row["effort"], row["sized"], row["effort_source"]) == ("low", True, "sizer")


def test_effort_escalated_records_an_upward_change(run):
    run.emit("effort_decided", key="build/x", level="medium", source="sizer")
    run.emit("effort_escalated", key="build/x", trigger="gate", **{"from": "medium", "to": "high"})
    row = run.state["steps"]["build/x"]
    assert row["effort"] == "high" and row["effort_changed"] == "up"
    assert run.state["effort_changes"][-1] == {"key": "build/x", "from": "medium", "to": "high", "reason": "gate"}


def test_a_sizer_call_makes_no_step_row(run):
    run.emit("agent_started", agent="claude", pid=5, model="haiku", effort="low", step="build/x/size",
             sizing=True, sizer=True)
    run.emit("agent_session", session_id="s9", model="claude-haiku-5-5", key="build/x/size", pid=5, sizer=True)
    run.emit("agent_turn", session_id="s9", key="build/x/size", sizer=True, cost=0.01)
    run.emit("agent_exited", session_id="s9", key="build/x/size", sizer=True, exit_code=0, cost=0.01)
    assert not any(k.endswith("/size") for k in run.state["steps"])
    assert run.state["spend_usd"] > 0
    (gone,) = run.state["exited"]
    assert gone["sizer"] is True


def test_sizer_started_sizer_finished_and_plan_sized_change_no_state(run):
    before = copy.deepcopy(run.state["steps"])
    run.emit("sizer_started", key="build/x", tree="t", head="h", state="s")
    run.emit("sizer_finished", key="build/x/size")
    run.emit("plan_sized", key="build/plan", digest="d", tasks=2)
    assert run.state["steps"] == before


def test_sizer_finished_needs_a_key(run):
    with pytest.raises(EventError):
        run.emit("sizer_finished")


# --------------------------------------------------------------------------- route profile


def test_route_profile_sets_state_route(run):
    assert initial_state()["route"] is None and run.state["route"] is None
    facts = {"answers": None, "tasks": None, "files": None, "security": False}
    run.emit("route_profile", profile="S", applied=True, proposed_by="rule", upgraded_from=None, facts=facts, reason="a")
    run.emit("route_profile", profile="M", applied=True, proposed_by="runner", upgraded_from="S", facts=facts, reason="")
    route = run.state["route"]
    assert (route["profile"], route["applied"], route["proposed_by"], route["upgraded_from"]) == ("M", True, "runner", "S")
    assert route["facts"] == facts and route["reason"] == ""
    assert state_json(run) == replay(run.events.read()) == run.state


def test_a_route_profile_without_a_profile_is_refused(run):
    with pytest.raises(EventError, match="profile"):
        run.emit("route_profile", applied=True)
    assert run.state["route"] is None
    skipped = replay([{"seq": 1, "ts": "2026-11-17T10:00:00.000+00:00", "type": "route_profile", "applied": True}])
    assert skipped["route"] is None and skipped["malformed_events"]


@pytest.mark.parametrize("event", [{"key": "build/impl"}, {"cap": "turns"}])
def test_a_session_capped_without_its_key_or_cap_is_malformed(event):
    state = reduce(initial_state(), {"type": "session_capped", "seq": 1, "wrap_up": True, **event})
    assert [m["type"] for m in state["malformed_events"]] == ["session_capped"]
    ok = reduce(initial_state(), {"type": "session_capped", "seq": 1, "key": "build/impl", "cap": "turns", "wrap_up": True})
    assert ok["malformed_events"] == []


# --------------------------------------------------------------------------- backlog claims


CLAIM = {"item": "crm", "ref": "refs/agentflow/claims/crm", "sha": "a" * 40, "phase": "define", "status": "running"}


def _claim_event(seq: int, etype: str, **fields) -> dict:
    return {"seq": seq, "ts": "2026-11-25T10:00:00.000+00:00", "type": etype, **fields}


GIT_ROW = {"where": "git", "work_item": "", "comment": "", "tag": ""}  # what a git claim's row holds besides CLAIM's keys
BOARDS = {"item": "ab-42", "where": "boards", "work_item": "42", "ref": "AB#42", "sha": "", "phase": "define",
          "status": "running", "rev": 3, "comment": "7", "by": "Dana Lee", "tag": "agentflow:in-progress"}


def test_claim_events_fold_into_state_claim():
    state = initial_state()
    assert state["claim"] is None
    state = reduce(state, _claim_event(1, "item_claimed", **CLAIM))
    assert state["claim"] == {**CLAIM, **GIT_ROW, "released": False, "lost": False}
    state = reduce(state, _claim_event(2, "claim_advanced", item="crm", sha="b" * 40, phase="build", status="waiting"))
    assert state["claim"] == {**CLAIM, **GIT_ROW, "sha": "b" * 40, "phase": "build", "status": "waiting",
                              "released": False, "lost": False}
    before = copy.deepcopy(state["claim"])
    for failed in (_claim_event(3, "claim_sync_failed", item="crm", action="advance", error="no route"),
                   _claim_event(4, "claim_release_failed", item="crm", error="no route")):
        state = reduce(state, failed)
        assert state["claim"] == before and state["malformed_events"] == []
    state = reduce(state, _claim_event(5, "claim_lost", item="crm", why="held by another run"))
    assert state["claim"]["lost"] is True and state["claim"]["released"] is False
    state = reduce(state, _claim_event(6, "item_claimed", **{**CLAIM, "sha": "c" * 40}))  # approved: claimed again
    assert state["claim"] == {**CLAIM, **GIT_ROW, "sha": "c" * 40, "released": False, "lost": False}
    state = reduce(state, _claim_event(7, "claim_released", item="crm", reason="finished"))
    assert state["claim"]["released"] is True and state["claim"]["lost"] is False


def test_item_claimed_boards_row():
    state = reduce(initial_state(), _claim_event(1, "item_claimed", **BOARDS))
    assert state["claim"] == {"item": "ab-42", "where": "boards", "work_item": "42", "ref": "AB#42", "sha": "",
                              "phase": "define", "status": "running", "comment": "7", "tag": "agentflow:in-progress",
                              "released": False, "lost": False}
    assert state["malformed_events"] == []
    # an event of a git claim names no `where`: it reads as git and has no work item, comment or tag
    git = reduce(initial_state(), _claim_event(1, "item_claimed", **CLAIM))
    assert {key: git["claim"][key] for key in GIT_ROW} == GIT_ROW


def test_claim_advanced_updates_comment_only_when_present():
    state = reduce(initial_state(), _claim_event(1, "item_claimed", **BOARDS))
    state = reduce(state, _claim_event(2, "claim_advanced", item="ab-42", where="boards", sha="", phase="build",
                                       status="waiting"))
    assert state["claim"]["comment"] == "7" and state["claim"]["phase"] == "build"  # no comment on the event: kept
    state = reduce(state, _claim_event(3, "claim_advanced", item="ab-42", where="boards", sha="", phase="build",
                                       status="running", comment="9"))
    assert state["claim"]["comment"] == "9" and state["claim"]["status"] == "running"
    assert state["claim"]["where"] == "boards" and state["claim"]["work_item"] == "42"


def test_claim_comment_posted_sets_comment():
    state = reduce(initial_state(), _claim_event(1, "item_claimed", **{**BOARDS, "comment": ""}))
    state = reduce(state, _claim_event(2, "claim_comment_posted", item="ab-42", where="boards", comment="12",
                                       reposted=False))
    assert state["claim"]["comment"] == "12" and state["malformed_events"] == []
    alone = reduce(initial_state(), _claim_event(1, "claim_comment_posted", item="ab-42", comment="12"))
    assert alone["claim"] is None  # no claim to give a comment to: nothing is invented


@pytest.mark.parametrize("etype, fields, missing", [
    ("claim_comment_posted", {"item": "ab-42"}, "comment"),
    ("claim_comment_posted", {"comment": "7"}, "item"),
    ("work_item_moved", {"to": "Active"}, "issue"),
    ("work_item_moved", {"issue": "42"}, "to"),
    ("work_item_not_moved", {"reason": "unknown_state"}, "issue"),
    ("work_item_not_moved", {"issue": "42"}, "reason"),
])
def test_new_events_required_fields(etype, fields, missing):
    [bad] = reduce(initial_state(), _claim_event(1, etype, **fields))["malformed_events"]
    assert bad["type"] == etype and repr(missing) in bad["error"]
    ok = {"claim_comment_posted": {"item": "i", "comment": "1"}, "work_item_moved": {"issue": "42", "to": "Active"},
          "work_item_not_moved": {"issue": "42", "reason": "unknown_state"}}[etype]
    assert reduce(initial_state(), _claim_event(1, etype, **ok))["malformed_events"] == []


def test_claim_events_without_a_claim_do_not_invent_one():
    for event in (_claim_event(1, "claim_advanced", item="crm", sha="b" * 40, phase="build", status="running"),
                  _claim_event(2, "claim_lost", item="crm", why="gone"),
                  _claim_event(3, "claim_released", item="crm", reason="finished")):
        assert reduce(initial_state(), event)["claim"] is None


@pytest.mark.parametrize("etype, fields, missing", [
    ("item_claimed", {k: v for k, v in CLAIM.items() if k != "sha"}, "sha"),
    ("item_claimed", {k: v for k, v in CLAIM.items() if k != "item"}, "item"),
    ("claim_advanced", {"item": "crm", "phase": "build", "status": "running"}, "sha"),
    ("claim_released", {"item": "crm"}, "reason"),
    ("claim_lost", {"item": "crm"}, "why"),
    ("claim_sync_failed", {"item": "crm", "action": "advance"}, "error"),
    ("claim_release_failed", {"item": "crm"}, "error"),
])
def test_claim_events_need_their_fields(etype, fields, missing):
    state = reduce(initial_state(), _claim_event(1, etype, **fields))
    assert state["claim"] is None
    [bad] = state["malformed_events"]
    assert bad["type"] == etype and repr(missing) in bad["error"]


def test_a_run_from_before_claims_has_no_claim_key_and_still_loads():
    old = initial_state()
    del old["claim"]  # state.json written before this change
    assert reduce(old, _claim_event(1, "claim_lost", item="crm", why="gone")).get("claim") is None


def test_a_claim_lost_stop_waits_behind_the_runs_own_stop():
    state = reduce(initial_state(), _claim_event(1, "item_claimed", **CLAIM))
    state = reduce(state, _claim_event(2, "hitl_raised", kind="blocked", key="define/draft", summary="which db?"))
    state = reduce(state, _claim_event(3, "hitl_raised", kind="claim_lost", key="define/claim", summary="gone"))
    assert state["waiting"]["key"] == "define/draft" and state["status"] == "waiting_human"
    assert [w["key"] for w in state["waiting_queue"]] == ["define/claim"]
    state = reduce(state, _claim_event(4, "hitl_approved", key="define/draft", kind="blocked", summary="which db?"))
    assert state["waiting"]["key"] == "define/claim" and state["status"] == "waiting_human"
    state = reduce(state, _claim_event(5, "hitl_raised", kind="claim_lost", key="define/claim", summary="again"))
    assert state["waiting"]["summary"] == "again" and state["waiting_queue"] == []  # its own key: it replaces itself
    alone = reduce(initial_state(), _claim_event(1, "hitl_raised", kind="claim_lost", key="plan/claim", summary="x"))
    assert alone["waiting"]["key"] == "plan/claim" and alone["status"] == "waiting_human"


# --------------------------------------------------------------------------- queued review findings


F1 = {"digest": "d" * 12, "severity": "medium", "title": "first", "key": "review/branch_review"}
F2 = {"digest": "e" * 12, "severity": "high", "title": "second", "key": "review/branch_review"}


def test_queued_findings_and_filed_issues_reduce_into_state(run):
    assert run.state["queued_findings"] == [] and run.state["finding_issues"] == {}
    run.emit("findings_queued", phase="review", findings=[F1, F2])
    run.emit("finding_issue_opened", digest=F1["digest"], issue=101, url="https://github.com/o/r/issues/101",
             key="review/branch_review", severity="medium")
    assert run.state["queued_findings"] == [F1, F2]
    assert run.state["finding_issues"] == {F1["digest"]: {
        "issue": 101, "url": "https://github.com/o/r/issues/101", "key": "review/branch_review", "severity": "medium",
        "link": ""}}
    run.emit("findings_queued", phase="review", findings=[{**F2, "digest": "f" * 12}])
    assert [f["digest"] for f in run.state["queued_findings"]] == [F1["digest"], F2["digest"], "f" * 12]
    assert state_json(run) == replay(run.events.read()) == run.state


def test_a_finding_issue_event_without_its_fields_is_refused(run):
    with pytest.raises(EventError, match="url"):
        run.emit("finding_issue_opened", digest="d" * 12, issue=1)
    with pytest.raises(EventError, match="findings"):
        run.emit("findings_queued", phase="review")
    with pytest.raises(EventError, match="digest"):
        run.emit("finding_issue_failed", error="boom")
    with pytest.raises(EventError, match="label"):
        run.emit("finding_label_failed", error="boom")
    assert run.state["queued_findings"] == [] and run.state["finding_issues"] == {}


def test_finding_issue_opened_link_defaults_for_an_old_event(run):
    run.emit("finding_issue_opened", digest=F1["digest"], issue=101, url="u")
    run.emit("finding_issue_opened", digest=F2["digest"], issue=102, url="v", link="parent")
    assert run.state["finding_issues"][F1["digest"]]["link"] == ""
    assert run.state["finding_issues"][F2["digest"]]["link"] == "parent"
    with pytest.raises(EventError, match="digest"):
        run.emit("finding_link_failed", error="boom")
    run.emit("finding_link_failed", digest=F2["digest"], error="boom")
    assert state_json(run) == replay(run.events.read()) == run.state


def test_a_run_from_before_queued_findings_still_loads():
    old = initial_state()
    del old["queued_findings"], old["finding_issues"]  # state.json written before this change
    state = reduce(old, _claim_event(1, "findings_queued", phase="review", findings=[F1]))
    state = reduce(state, _claim_event(2, "finding_issue_opened", digest=F1["digest"], url="u", issue=3))
    assert state["queued_findings"] == [F1] and state["finding_issues"][F1["digest"]]["issue"] == 3


@pytest.mark.parametrize(
    ("etype", "fields"),
    [
        ("auto_merge_waiting", ("key", "sha", "reason")),
        ("merge_requested", ("key", "sha")),
        ("merge_cancelled", ("key", "sha", "cancelled")),
    ],
)
def test_a5_required_rows(run, etype, fields):
    assert REQUIRED[etype] == fields
    with pytest.raises(EventError, match=fields[-1]):
        run.emit(etype, **{name: "x" for name in fields[:-1]})


def test_run_started_github_git_auth_is_optional(repo, cfg):
    plain = Run.create(cfg, repo, "feature", {"module": "crm"})
    named = Run.create(cfg, repo, "feature", {"module": "crm"}, host_facts={"github_git_auth": "gh"})
    before = sorted(p.name for p in runs_root(repo).iterdir())
    with pytest.raises(ValueError):  # a key outside the five would overwrite an event field: nothing is created
        Run.create(cfg, repo, "feature", {"module": "crm"}, host_facts={"forge": "github"})
    assert sorted(p.name for p in runs_root(repo).iterdir()) == before
    [plain_event] = [e for e in plain.events.read() if e["type"] == "run_started"]
    [named_event] = [e for e in named.events.read() if e["type"] == "run_started"]
    assert "github_git_auth" not in plain_event
    assert named_event["github_git_auth"] == "gh"
    # the reducer ignores the field: the same event with and without it reduces to the same state
    bare = {k: v for k, v in named_event.items() if k != "github_git_auth"}
    assert reduce(initial_state(), named_event) == reduce(initial_state(), bare)
    source = Path(__file__).resolve().parents[1].joinpath("state.py").read_text(encoding="utf-8")
    imported = [
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
        if "git_auth" in alias.name or "git_auth" in (getattr(node, "module", None) or "")
    ]
    assert imported == []
