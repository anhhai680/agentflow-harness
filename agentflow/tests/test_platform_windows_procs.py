"""The process-tree family of the Windows backend (issue #237, W2): spawn options, Job Objects, liveness, tree checks.

The two option tests run everywhere. The rest call the real Windows API and run in the windows CI job only."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentflow import gates, platform_compat, platform_windows_api, platform_windows_jobs, platform_windows_procs

REPO_ROOT = Path(__file__).resolve().parents[2]
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]

win32_only = pytest.mark.skipif(sys.platform != "win32", reason="real Windows process calls")


@pytest.fixture
def spawn():
    """`spawn(args, **kw)` starts a child and always kills and reaps it at teardown."""
    children: list[subprocess.Popen] = []

    def start(args, **kwargs):
        proc = subprocess.Popen(args, **kwargs)
        children.append(proc)
        return proc

    try:
        yield start
    finally:
        for proc in children:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()


def _tracked(spawn, args, **kwargs) -> subprocess.Popen:
    proc = spawn(args, **platform_compat.spawn_options(), **kwargs)
    platform_compat.track(proc)
    return proc


def _tree_code(pidfile: Path, *, ignore_break: bool = False) -> list[str]:
    """A child that starts a sleeping grandchild, writes the grandchild's PID to `pidfile`, then sleeps."""
    code = ("import signal, subprocess, sys, time\n"
            + ("signal.signal(signal.SIGBREAK, signal.SIG_IGN)\n" if ignore_break else "")
            + "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
              f"open({str(pidfile)!r}, 'w').write(str(g.pid))\n"
              "time.sleep(60)\n")
    return [sys.executable, "-c", code]


def _grandchild_pid(pidfile: Path, seconds: float = 20.0) -> int:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        text = pidfile.read_text() if pidfile.exists() else ""
        if text.isdigit():
            return int(text)
        time.sleep(0.05)
    raise AssertionError(f"no grandchild PID in {pidfile}")


def _wait_gone(pid: int, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not platform_compat.pid_alive(pid):
            return True
        time.sleep(0.05)
    return False


def _reaped_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_spawn_options_are_suspended_in_a_new_group():
    assert platform_windows_procs.spawn_options() == {"creationflags": 0x4 | 0x200}


def test_detach_options_are_a_detached_new_group():
    assert platform_windows_procs.detach_options() == {"creationflags": 0x200 | 0x8}


def test_job_names_use_the_leader_pid():
    assert platform_windows_jobs.job_name(4321) == "Local\\agentflow-4321"


def test_tree_check_reasons_match_the_posix_texts():
    assert platform_windows_jobs.REASON_GONE == "it is not running (or not ours)"
    assert platform_windows_jobs.REASON_OUR_GROUP == "it is in this process's or the runner's process group"
    assert platform_windows_jobs.REASON_NOT_LEADER == "it is not the session leader the runner starts each agent as"


@pytest.mark.parametrize("pid", [0, -1, 2**32, 2**40])
def test_a_pid_outside_the_dword_range_is_never_a_valid_pid(pid):
    assert platform_windows_jobs.valid_pid(pid) is False


@win32_only
def test_spawn_track_kill_tree_ends_child_and_grandchild(spawn, tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    proc = _tracked(spawn, _tree_code(pidfile))
    grandchild = _grandchild_pid(pidfile)
    assert platform_compat.pid_alive(grandchild)
    platform_compat.kill_tree(proc.pid)
    proc.wait(timeout=10)
    assert _wait_gone(grandchild)
    assert platform_windows_jobs.held_pids() == frozenset()


@win32_only
def test_terminate_then_kill_ends_a_child_that_ignores_ctrl_break(spawn, tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    proc = _tracked(spawn, _tree_code(pidfile, ignore_break=True))
    grandchild = _grandchild_pid(pidfile)
    platform_compat.terminate_tree(proc.pid)  # delivered and ignored, or undeliverable without a console
    time.sleep(0.5)
    assert proc.poll() is None
    platform_compat.kill_tree(proc.pid)
    proc.wait(timeout=10)
    assert _wait_gone(grandchild)


@win32_only
def test_gate_timeout_ends_the_gates_children(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    exe = sys.executable.replace("\\", "/")
    command = (f'"{exe}" -c "import subprocess, sys, time; '
               "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
               f"open('{pidfile.as_posix()}', 'w').write(str(g.pid)); time.sleep(60)\"")
    code, _tail = gates._shell(command, tmp_path, 2.0)
    assert code is None
    assert _wait_gone(_grandchild_pid(pidfile))


@win32_only
def test_cancel_from_a_second_process_ends_the_tree_through_the_named_job(spawn, tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    proc = _tracked(spawn, _tree_code(pidfile))
    grandchild = _grandchild_pid(pidfile)
    code = f"from agentflow import platform_compat; platform_compat.kill_tree({proc.pid})"
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    proc.wait(timeout=10)
    assert _wait_gone(grandchild)


@win32_only
def test_track_failure_leaves_no_suspended_child(spawn, monkeypatch):
    def refuse(name):
        raise platform_windows_api.win_error(platform_windows_api.ERROR_ALREADY_EXISTS)

    monkeypatch.setattr(platform_windows_jobs, "_create_job", refuse)
    proc = spawn(SLEEPER, **platform_compat.spawn_options())
    with pytest.raises(OSError):
        platform_compat.track(proc)
    proc.wait(timeout=5)
    assert platform_windows_jobs.held_pids() == frozenset()


@win32_only
def test_finished_children_release_their_job_handles(spawn):
    for _ in range(3):
        _tracked(spawn, [sys.executable, "-c", "pass"]).wait(timeout=20)
    fourth = _tracked(spawn, SLEEPER)
    assert platform_windows_jobs.held_pids() == frozenset({fourth.pid})


@win32_only
def test_pid_alive_true_for_self_false_for_a_reaped_child():
    assert platform_compat.pid_alive(os.getpid()) is True
    assert platform_compat.pid_alive(_reaped_pid()) is False


@win32_only
def test_detached_child_survives_the_parents_kill_tree(spawn):
    detached = spawn(SLEEPER, **platform_compat.detach_options())
    leader = _tracked(spawn, SLEEPER)
    platform_compat.kill_tree(leader.pid)
    leader.wait(timeout=10)
    assert platform_compat.pid_alive(detached.pid) is True
    with pytest.raises(ProcessLookupError):  # it is in no job, so the tree calls have nothing to act on
        platform_compat.kill_tree(detached.pid)
    assert detached.poll() is None


@win32_only
def test_tree_check_reasons(spawn):
    leader = _tracked(spawn, SLEEPER)
    loose = spawn(SLEEPER)
    gone = _reaped_pid()
    assert platform_compat.tree_check(os.getpid(), None) == platform_windows_jobs.REASON_OUR_GROUP
    assert platform_compat.tree_check(leader.pid, os.getpid()) is None
    assert platform_compat.tree_check(loose.pid, os.getpid()) == platform_windows_jobs.REASON_NOT_LEADER
    assert platform_compat.tree_check(gone, os.getpid()) == platform_windows_jobs.REASON_GONE
    assert platform_compat.tree_check(leader.pid, gone) is None
    assert loose.poll() is None


@win32_only
def test_process_info_gives_a_start_time_and_no_command(spawn):
    leader = _tracked(spawn, SLEEPER)
    info = platform_compat.process_info(leader.pid)
    assert info is not None
    assert abs(info[0] - time.time()) < 120
    assert info[1] is None


@win32_only
def test_rss_mb_needs_the_pid_in_the_groups_job(spawn):
    leader = _tracked(spawn, SLEEPER)
    env = dict(os.environ)
    assert platform_compat.rss_mb(leader.pid, leader.pid, env=env, timeout_s=5) > 0
    assert platform_compat.rss_mb(os.getpid(), leader.pid, env=env, timeout_s=5) is None


@win32_only
def test_terminate_and_kill_tree_raise_processlookuperror_with_no_job(spawn):
    loose = spawn(SLEEPER)
    with pytest.raises(ProcessLookupError):
        platform_compat.terminate_tree(loose.pid)
    with pytest.raises(ProcessLookupError):
        platform_compat.kill_tree(loose.pid)
    assert loose.poll() is None  # never a `TerminateProcess` on a bare PID
