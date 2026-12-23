"""A gate that times out waits for the other gates on the machine, runs once more, and stops `gate_timeout` if it
times out again; it never costs a fix session (issue 84, G3)."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime

from agentflow import autonomy, gate_registry, run_control, step_gates_lane
import pytest
from test_agent_step import KEY, hitl_kinds, make_phase, make_step, run_step

PY = sys.executable
TIMEOUT_MIN = 0.02  # 1.2 s


def hang_once(marker) -> str:
    """Times out the first time it runs, passes the second."""
    return f"if [ -f {marker} ]; then echo ok; else touch {marker}; sleep 30; fi"


def configure(flow_repo, run: str, **extra) -> None:
    gate = {"run": run, "timeout_min": TIMEOUT_MIN} | extra
    flow_repo.configure({"gates": {"slowgate": gate}})


def register_other(pid: int, gate: str = "e2e") -> None:
    """A registry entry of another repository's run, held by the live process `pid`."""
    folder = gate_registry._folder(None)
    folder.mkdir(parents=True, exist_ok=True)
    entry = {"pid": pid, "repo": "other-repo", "run": "other-run", "gate": gate, "started_at": "2026-01-01T00:00:00Z"}
    (folder / f"{pid}-test.json").write_text(json.dumps(entry), encoding="utf-8")


def test_timeout_retries_once_without_fix_session(flow_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    configure(flow_repo, hang_once(tmp_path / "marker"))
    run = flow_repo.new_run()
    assert run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True)) == "done"
    results = flow_repo.events(run, "gate_result")
    assert [(e["passed"], e.get("timed_out", False)) for e in results] == [(False, True), (True, False)]
    waits = flow_repo.events(run, "gate_timeout_wait")
    assert len(waits) == 1 and waits[0]["gates"] == ["slowgate"] and waits[0]["waited_on"] == []
    assert waits[0]["max_wait_s"] == TIMEOUT_MIN * 60
    assert flow_repo.events(run, "fix_attempt") == []
    assert len(flow_repo.calls()) == 1


def test_second_timeout_stops_gate_timeout(flow_repo, monkeypatch):
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    configure(flow_repo, "sleep 30")
    run = flow_repo.new_run()
    assert run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True)) == "stopped"
    assert hitl_kinds(flow_repo, run) == ["gate_timeout"]
    summary = flow_repo.events(run, "hitl_raised")[0]["summary"]
    assert "slowgate" in summary and "1.2" in summary
    assert [e.get("timed_out") for e in flow_repo.events(run, "gate_result")] == [True, True]
    assert flow_repo.events(run, "fix_attempt") == []
    assert len(flow_repo.calls()) == 1


def at(event: dict) -> datetime:
    return datetime.fromisoformat(event["ts"])


def test_timeout_waits_for_running_gates(flow_repo, tmp_path, monkeypatch):
    """The retry starts once the other gate has left, long before `max_wait_s` (6 s) is up."""
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    configure(flow_repo, hang_once(tmp_path / "marker"), timeout_min=0.1)  # 6 s
    run = flow_repo.new_run()
    other = subprocess.Popen(["sleep", "60"])
    left_at: list[datetime] = []

    def leave_when_waiting() -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if flow_repo.events(run, "gate_timeout_wait"):
                time.sleep(0.6)
                other.kill()
                other.wait()  # reaped: the pid is gone, so the registry no longer lists the entry
                left_at.append(datetime.now(UTC))
                return
            time.sleep(0.05)

    try:
        register_other(other.pid)
        thread = threading.Thread(target=leave_when_waiting)
        thread.start()
        assert run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True)) == "done"
        thread.join()
    finally:
        other.kill()
        other.wait()
    (wait,) = flow_repo.events(run, "gate_timeout_wait")
    assert wait["waited_on"] == ["other-repo/other-run/e2e"]
    assert wait["max_wait_s"] == pytest.approx(6.0)
    first, retry = flow_repo.events(run, "gate_result")
    assert (first["passed"], retry["passed"]) == (False, True)
    assert left_at and at(retry) >= left_at[0]  # not before the other gate left
    assert (at(retry) - at(wait)).total_seconds() < 3  # and without waiting out max_wait_s


def test_timeout_wait_ends_after_max_wait(flow_repo, tmp_path, monkeypatch):
    """A gate that never leaves is waited on for `max_wait_s` (1.2 s), then the retry runs anyway."""
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    configure(flow_repo, hang_once(tmp_path / "marker"))
    run = flow_repo.new_run()
    other = subprocess.Popen(["sleep", "60"])
    try:
        register_other(other.pid)
        assert run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True)) == "done"
    finally:
        other.kill()
        other.wait()
    (wait,) = flow_repo.events(run, "gate_timeout_wait")
    assert wait["waited_on"] == ["other-repo/other-run/e2e"]
    _, retry = flow_repo.events(run, "gate_result")
    waited = (at(retry) - at(wait)).total_seconds()
    assert TIMEOUT_MIN * 60 - 0.1 <= waited < 10  # it waited the whole max_wait_s, not until the sleeper's 60 s


def test_timeout_wait_ends_on_pause(flow_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    configure(flow_repo, hang_once(tmp_path / "marker"), timeout_min=0.05)  # 3 s
    run = flow_repo.new_run()
    other = subprocess.Popen(["sleep", "60"])
    try:
        register_other(other.pid)

        def pause_when_waiting() -> None:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if flow_repo.events(run, "gate_timeout_wait"):
                    run_control.pause(run, "test")
                    return
                time.sleep(0.05)

        thread = threading.Thread(target=pause_when_waiting)
        thread.start()
        outcome = run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True))
        thread.join()
    finally:
        other.kill()
        other.wait()
    assert outcome == "stopped"
    assert hitl_kinds(flow_repo, run) == []
    assert [e["passed"] for e in flow_repo.events(run, "gate_result")] == [False]  # no retry
    assert flow_repo.events(run, "fix_attempt") == []


def test_timeout_does_not_use_fix_attempts(flow_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    flow_repo.configure({"defaults": {"fix_attempts": 0},
                         "gates": {"slowgate": {"run": hang_once(tmp_path / "marker"), "timeout_min": TIMEOUT_MIN}}})
    run = flow_repo.new_run()
    assert run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True)) == "done"
    assert flow_repo.events(run, "fix_attempt") == []
    assert len(flow_repo.events(run, "gate_timeout_wait")) == 1


def test_a_retry_that_fails_is_an_ordinary_failure(flow_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    marker = tmp_path / "marker"
    run_cmd = f"if [ -f {marker} ]; then echo broken; exit 1; else touch {marker}; sleep 30; fi"
    configure(flow_repo, run_cmd)
    run = flow_repo.new_run()
    assert run_step(flow_repo, make_step(gates=["slowgate"], fix_loop=True)) == "stopped"
    assert flow_repo.events(run, "fix_attempt")  # the retry's own failure is the fix loop's
    assert hitl_kinds(flow_repo, run) == ["fix_attempts_exhausted"]


def test_prerun_timeout_is_not_fix_first(flow_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)
    configure(flow_repo, hang_once(tmp_path / "marker"))
    run = flow_repo.new_run()
    step = make_step(gates=["slowgate"], fix_loop=True, gates_first=True)
    assert flow_repo.executor().run_steps(make_phase(step), [step], "build")[0] == "done"
    assert flow_repo.events(run, "fix_attempt") == []
    (call,) = flow_repo.calls()
    assert "The runner ran these gates on tree" in call["argv"][-1]
    # the step's own gate run settled it: the prerun timed out, the retry passed
    assert [(e["passed"], e.get("timed_out", False)) for e in flow_repo.events(run, "gate_result")] == [
        (False, True), (True, False)]


def test_idle_s_covers_longest_gate_timeout(flow_repo):
    flow_repo.configure({"watchdog": {"no_progress_min": 5}, "gates": {"huge": {"run": "true", "timeout_min": 120}}})
    flow_repo.new_run()
    _, tool = flow_repo.executor()._idle_s()
    assert tool >= 120 * 60


def test_idle_s_without_a_per_gate_timeout_keeps_the_default(flow_repo):
    cfg = flow_repo.configure({"watchdog": {"no_progress_min": 5}})
    flow_repo.new_run()
    _, tool = flow_repo.executor()._idle_s()
    assert tool == cfg.defaults.gate_timeout_min * 60


def test_gate_timeout_not_auto_resolved(flow_repo):
    cfg = flow_repo.configure(autopilot=True)
    assert "gate_timeout" not in cfg.autonomy["resolve_kinds"]
    assert autonomy.eligible(cfg, "fix_attempts_exhausted", KEY, []) is True  # the phase does resolve other stops
    assert autonomy.eligible(cfg, "gate_timeout", KEY, []) is False
