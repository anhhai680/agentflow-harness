"""A gate's output streams to its log while it runs, and a timeout is marked `timed_out` (issue 84, G1 and G3)."""
from __future__ import annotations

import dataclasses
import sys
import threading
import time

from agentflow.config import Gate, load_config
from agentflow.gates import TAIL_MAX_BYTES, run_gates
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
