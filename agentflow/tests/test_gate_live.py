"""A gate's output streams to its log while it runs, and a timeout is marked `timed_out` (issue 84, G1 and G3)."""
from __future__ import annotations

import dataclasses
import json
import sys
import threading
import time

from agentflow import gate_registry, pack
from agentflow.config import Affected, Gate, gate_timeout_s, load_config
from agentflow.gates import (TAIL_MAX_BYTES, GateStart, command_digest, record_results, run_gates,
                             run_gates_reusing)
from agentflow.metrics import expected_gate_s, passing_durations
from conftest import PYTHON_CONFIG

PY = sys.executable


def cfg_with(gates: dict[str, Gate], timeout_min: float | None = None):
    cfg = load_config(PYTHON_CONFIG)
    defaults = cfg.defaults if timeout_min is None else dataclasses.replace(cfg.defaults, gate_timeout_min=timeout_min)
    return dataclasses.replace(cfg, gates=gates, gate_sets={}, defaults=defaults)


def test_log_grows_while_gate_runs(tmp_git, tmp_path):
    run = f"{PY} -c \"print('a', flush=True); import time; time.sleep(2); print('b')\""
    cfg = cfg_with({"slow": Gate(name="slow", run=run)})
    log = tmp_path / "logs" / "slow.log"
    results: list = []
    thread = threading.Thread(target=lambda: results.extend(run_gates(cfg, ["slow"], tmp_git, tmp_path / "logs")))
    thread.start()
    try:
        deadline = time.monotonic() + 1.5
        seen = ""
        while time.monotonic() < deadline:
            if log.exists():
                seen = log.read_text()
                if "a" in seen.split("\n", 1)[-1]:
                    break
            time.sleep(0.05)
        assert seen.startswith(f"$ {run}\n")
        assert "a" in seen[len(f"$ {run}\n"):]
        assert thread.is_alive()  # the gate is still running, and its first line is already in the log
    finally:
        thread.join()
    assert results[0].passed
    assert "b" in log.read_text()


def test_shell_streams_binary_and_unterminated_output(tmp_git, tmp_path):
    run = f"{PY} -c \"import sys; sys.stdout.buffer.write(b'\\xff' * 200000)\""
    cfg = cfg_with({"bin": Gate(name="bin", run=run)})
    (res,) = run_gates(cfg, ["bin"], tmp_git, tmp_path / "logs")
    assert res.passed
    assert len(res.raw_tail.encode()) <= TAIL_MAX_BYTES * 3
    assert res.log_path.stat().st_size >= 200_000


def test_timeout_sets_timed_out(tmp_git, tmp_path):
    cfg = cfg_with({"hang": Gate(name="hang", run="sleep 5", timeout_min=0.02)})
    (res,) = run_gates(cfg, ["hang"], tmp_git, tmp_path / "logs")
    assert res.timed_out is True
    assert res.exit_code is None
    assert res.passed is False
    assert res.reason.startswith("timed out after ")
    assert res.log_path.read_text().rstrip().endswith("]")
    assert "[agentflow: killed after " in res.log_path.read_text().splitlines()[-1]


def test_per_gate_timeout_overrides_default(tmp_git, tmp_path):
    cfg = cfg_with({"ok": Gate(name="ok", run="sleep 2", timeout_min=1)}, timeout_min=0.02)
    (res,) = run_gates(cfg, ["ok"], tmp_git, tmp_path / "logs")
    assert res.passed and not res.timed_out


def test_an_ordinary_failure_is_not_timed_out(tmp_git, tmp_path):
    cfg = cfg_with({"bad": Gate(name="bad", run="exit 3")})
    (res,) = run_gates(cfg, ["bad"], tmp_git, tmp_path / "logs")
    assert res.exit_code == 3 and res.timed_out is False


def _sleeper(seconds: float) -> str:
    return f"{PY} -c \"import time; time.sleep({seconds})\""


def test_on_start_fires_after_resource_lock(tmp_git, tmp_path):
    gates = {name: Gate(name=name, run=_sleeper(1), group=name, resource="db") for name in ("one", "two")}
    cfg = cfg_with(gates)
    starts: dict[str, tuple[float, GateStart]] = {}

    def on_start(start: GateStart) -> None:
        starts[start.gate] = (time.monotonic(), start)

    results = run_gates(cfg, ["one", "two"], tmp_git, tmp_path / "logs", on_start=on_start)
    done = time.monotonic()
    assert all(r.passed for r in results)
    assert sorted(starts) == ["one", "two"]
    first, second = sorted(starts.values(), key=lambda pair: pair[0])
    assert second[0] - first[0] >= 0.9  # the second one started only once the first one gave the resource back
    assert done - second[0] >= 0.9
    for name, (_, start) in starts.items():
        assert start.cmd == command_digest(gates[name], cfg.defaults.env)
        assert start.tier == "full"
        assert start.timeout_s == gate_timeout_s(cfg, gates[name])


def test_on_start_failure_does_not_stop_the_gate(tmp_git, tmp_path):
    cfg = cfg_with({"ok": Gate(name="ok", run="echo hi")})

    def on_start(_start: GateStart) -> None:
        raise RuntimeError("a broken listener")

    (res,) = run_gates(cfg, ["ok"], tmp_git, tmp_path / "logs", on_start=on_start)
    assert res.passed


def test_run_gates_reusing_emits_gate_started(run, tmp_git, tmp_path):
    cfg = cfg_with({"ok": Gate(name="ok", run="echo hi")})
    results = run_gates_reusing(cfg, run, "verify/verify", ["ok"], tmp_git, tmp_path / "logs", None)
    record_results(run, "verify/verify", results, "T0")
    events = [e for e in run.events.read() if e["type"] in ("gate_started", "gate_result")]
    assert [e["type"] for e in events] == ["gate_started", "gate_result"]
    started = events[0]
    assert started["key"] == "verify/verify" and started["gate"] == "ok" and started["tier"] == "full"
    assert started["cmd"] == events[1]["cmd"]
    assert started["timeout_s"] == gate_timeout_s(cfg, cfg.gates["ok"])
    assert started["expected_s"] is None


def test_gate_started_carries_the_median_of_earlier_passes(run, tmp_git, tmp_path):
    cfg = cfg_with({"ok": Gate(name="ok", run="echo hi")})
    cmd = command_digest(cfg.gates["ok"], cfg.defaults.env)
    for seconds in (10, 20, 30):
        run.emit("gate_result", key="verify/verify", gate="ok", passed=True, skipped=False, reason="", log=None,
                 duration_s=seconds, tree="T0", cmd=cmd)
    run_gates_reusing(cfg, run, "build/t1", ["ok"], tmp_git, tmp_path / "logs", None)
    (started,) = [e for e in run.events.read() if e["type"] == "gate_started"]
    assert started["expected_s"] == 20


def test_timed_out_gate_result_says_so(run, tmp_git, tmp_path):
    cfg = cfg_with({"hang": Gate(name="hang", run="sleep 5", timeout_min=0.02), "ok": Gate(name="ok", run="echo hi")})
    results = run_gates(cfg, ["hang", "ok"], tmp_git, tmp_path / "logs")
    record_results(run, "verify/verify", results, "T0")
    hang, ok = [e for e in run.events.read() if e["type"] == "gate_result"]
    assert hang["timed_out"] is True
    assert "timed_out" not in ok


def _result_event(ts: str, cmd: str, seconds: float, **fields) -> str:
    event = {"seq": 1, "ts": ts, "type": "gate_result", "key": "verify/verify", "gate": "unit", "passed": True,
             "skipped": False, "duration_s": seconds, "cmd": cmd, **fields}
    return json.dumps(event)


def test_expected_s_median_of_last_20():
    assert expected_gate_s([1, 2, 3]) == 2
    assert expected_gate_s([5, 5]) is None
    assert expected_gate_s([]) is None
    assert expected_gate_s([1000] * 5 + list(range(1, 21))) == 10.5  # the five oldest are past the last 20


def test_passing_durations_skips_what_is_not_a_full_pass(tmp_path):
    runs = tmp_path / "runs"
    (runs / "r1").mkdir(parents=True)
    (runs / "r2").mkdir()
    (runs / "r3").mkdir()  # no log
    (runs / "r1" / "events.jsonl").write_text("\n".join([
        _result_event("2026-01-02T00:00:00+00:00", "abc", 5),
        _result_event("2026-01-01T00:00:00+00:00", "abc", 4),
        _result_event("2026-01-03T00:00:00+00:00", "abc", 99, passed=False),
        _result_event("2026-01-03T00:00:00+00:00", "abc", 98, skipped=True),
        _result_event("2026-01-03T00:00:00+00:00", "abc", 97, tier="affected"),
        _result_event("2026-01-03T00:00:00+00:00", "other", 96),
        _result_event("2026-01-03T00:00:00+00:00", "abc", 95, reused_from="verify/verify"),
        "not json",
        _result_event("2026-01-03T00:00:00+00:00", "abc", "slow"),
        _result_event("2026-01-03T00:00:00+00:00", "abc", True),
    ]) + "\n", encoding="utf-8")
    (runs / "r2" / "events.jsonl").write_text(_result_event("2026-01-01T12:00:00+00:00", "abc", 6) + "\n", encoding="utf-8")
    assert passing_durations(runs, "abc") == [4, 6, 5]  # by ts, across runs
    assert passing_durations(tmp_path / "missing", "abc") == []


def test_registry_holds_full_tier_only(tmp_git, tmp_path):
    gate = Gate(name="slow", run=_sleeper(1.5), affected=Affected(run=f"{PY} -c \"import time; time.sleep(1.5)\" {{paths}}",
                                                                  paths=["*.py"]))
    cfg = cfg_with({"slow": gate})
    seen: list = []

    def watch() -> None:
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline and not seen:
            seen.extend(e for e in gate_registry.running() if e.gate == "slow")
            time.sleep(0.05)

    thread = threading.Thread(target=run_gates, args=(cfg, ["slow"], tmp_git, tmp_path / "logs"), kwargs={"run_id": "r-1"})
    thread.start()
    try:
        watch()
    finally:
        thread.join()
    assert [(e.run, e.gate, e.repo) for e in seen] == [("r-1", "slow", pack.repo_id(pack.main_checkout(tmp_git)))]
    assert gate_registry.running() == []

    (tmp_git / "a.py").write_text("x = 1\n", encoding="utf-8")
    seen.clear()
    thread = threading.Thread(target=run_gates, args=(cfg, ["slow"], tmp_git, tmp_path / "logs"),
                              kwargs={"run_id": "r-1", "tier": "affected", "changed": ["a.py"]})
    thread.start()
    try:
        watch()
    finally:
        thread.join()
    assert seen == []
    assert gate_registry.running() == []


def test_log_symlink_refused(tmp_git, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    target = tmp_path / "target.txt"
    target.write_text("keep")
    (logs / "bad.log").symlink_to(target)
    cfg = cfg_with({"bad": Gate(name="bad", run="echo hi")})
    (res,) = run_gates(cfg, ["bad"], tmp_git, logs)
    assert not res.passed
    assert res.reason.startswith("cannot write its log")
    assert target.read_text() == "keep"
