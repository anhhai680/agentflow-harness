"""Windows' `signal` module has no SIGKILL: the grace-then-kill paths must still reach `kill_tree`."""

import signal as real_signal
import subprocess
import types

from agentflow import agents, platform_compat, run_control


class _StubbornProc:
    pid = 77

    def poll(self):
        return None

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("agent", timeout)


def test_without_sigkill_the_agent_and_cancel_paths_still_kill_the_tree(monkeypatch):
    fake = types.SimpleNamespace(SIGTERM=real_signal.SIGTERM)
    monkeypatch.setattr(agents, "signal", fake)
    monkeypatch.setattr(run_control, "signal", fake)
    calls = []
    monkeypatch.setattr(platform_compat, "terminate_tree", lambda pid: calls.append(("term", pid)))
    monkeypatch.setattr(platform_compat, "kill_tree", lambda pid: calls.append(("kill", pid)))
    monkeypatch.setattr(agents, "KILL_GRACE_S", 0.01)
    agents._terminate(_StubbornProc())
    assert calls == [("term", 77), ("kill", 77)]
    calls.clear()
    assert run_control._signal(5, real_signal.SIGTERM) and run_control._signal(5, run_control.KILL)
    assert calls == [("term", 5), ("kill", 5)]
