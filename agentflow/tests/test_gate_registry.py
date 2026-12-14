"""`gate_registry`: the machine-wide list of running full-tier gates."""
from __future__ import annotations

import json
import os
import time

from agentflow import gate_registry, platform_compat

DEAD_PID = 2**22 + 12345  # above every pid macOS and the default Linux pid_max hand out


def _entry(folder, name, **fields):
    data = {"pid": os.getpid(), "repo": "r", "run": "run-a", "gate": "g", "started_at": "2026-01-01T00:00:00Z"}
    data.update(fields)
    path = folder / name
    path.write_text(json.dumps(data))
    return path


def test_enter_running_leave(tmp_path):
    path = gate_registry.enter("r1", "run-a", "engine_tests", root=tmp_path)
    assert path is not None
    found = gate_registry.running(root=tmp_path)
    assert [(e.gate, e.pid, e.repo, e.run) for e in found] == [("engine_tests", os.getpid(), "r1", "run-a")]
    gate_registry.leave(path)
    assert gate_registry.running(root=tmp_path) == []


def test_leave_none_does_nothing():
    gate_registry.leave(None)


def test_running_excludes_own_run(tmp_path):
    gate_registry.enter("r1", "run-a", "g1", root=tmp_path)
    gate_registry.enter("r1", "run-b", "g2", root=tmp_path)
    assert {e.gate for e in gate_registry.running(root=tmp_path)} == {"g1", "g2"}
    assert [e.gate for e in gate_registry.running(exclude_run="run-a", root=tmp_path)] == ["g2"]


def test_running_skips_dead_pid_and_garbage(tmp_path):
    folder = tmp_path / gate_registry.REGISTRY_DIR
    folder.mkdir()
    live = _entry(folder, f"{os.getpid()}-aaaaaaaa.json")
    dead = _entry(folder, f"{DEAD_PID}-bbbbbbbb.json", pid=DEAD_PID)
    (folder / "garbage.json").write_text("not json")
    (folder / "nested.json").write_text("[" * 4000)  # the JSON decoder's recursion limit, under the size cap
    (folder / "big.json").write_text(json.dumps({"pid": os.getpid(), "pad": "x" * 5000}))
    os.symlink(live, folder / "link.json")
    os.mkfifo(folder / "fifo.json")
    started = time.monotonic()
    found = gate_registry.running(root=tmp_path)
    assert time.monotonic() - started < 1
    assert len(found) == 1 and found[0].pid == os.getpid()
    assert not dead.exists()
    assert live.exists()


def test_symlinked_dir_fails_open(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    os.symlink(elsewhere, root / gate_registry.REGISTRY_DIR)
    assert gate_registry.enter("r1", "run-a", "g", root=root) is None
    assert list(elsewhere.iterdir()) == []
    _entry(elsewhere, f"{os.getpid()}-aaaaaaaa.json")
    assert gate_registry.running(root=root) == []


def test_a_pid_is_judged_by_the_platform_seam(monkeypatch):
    asked = []

    def gone(pid):
        asked.append(pid)
        return False

    monkeypatch.setattr(platform_compat, "pid_alive", gone)
    assert gate_registry._alive(4242) is False
    assert asked == [4242]


def test_an_os_error_from_the_seam_leaves_the_pid_alive(monkeypatch):
    def odd(pid):
        raise OSError("cannot tell")

    monkeypatch.setattr(platform_compat, "pid_alive", odd)
    assert gate_registry._alive(4242) is True
