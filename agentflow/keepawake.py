"""Keep the machine from sleeping while a runner works, best effort.

A run left alone for hours is the point of the runner, and a laptop that sleeps mid-gate stops it until someone
wakes the machine: the gate's clock stops with it, so the lost hours show in no gate's `duration_s`. While
`pipeline.advance` holds the run's lock, `holding()` keeps an inhibitor alive:

- macOS: `caffeinate -i -w <runner pid>` (idle sleep only; the lid and the power button still win);
- Linux with systemd: `systemd-inhibit --what=idle:sleep --mode=block`, around a `tail --pid=<runner pid>` that
  ends with the runner;
- Windows: `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` on the runner's thread, cleared when the
  block ends; no process is started, and Windows drops the state with the thread;
- anything else: nothing.

Either way the inhibitor ends with the runner's process, even one killed with SIGKILL, and `holding()` ends it as
soon as the runner stops (for a human, or at the end of the run), so a run that waits for a person does not keep the
machine awake. A missing program, or one that cannot start, never fails a run. `AGENTFLOW_NO_KEEPAWAKE=1` turns it
off (the test suite sets it).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator

from agentflow import platform_compat

OFF_ENV = "AGENTFLOW_NO_KEEPAWAKE"
WHY = "an agentflow run is working"
ES_CONTINUOUS = 0x80000000  # SetThreadExecutionState: the state stays until it is cleared
ES_SYSTEM_REQUIRED = 0x1  # the system is in use: no idle sleep


def inhibitor_argv(pid: int, platform: str | None = None) -> list[str] | None:
    """The command that keeps the machine awake until process `pid` ends, or None where there is none."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        caffeinate = shutil.which("caffeinate")
        return [caffeinate, "-i", "-w", str(pid)] if caffeinate else None
    if platform.startswith("linux"):
        inhibit, tail = shutil.which("systemd-inhibit"), shutil.which("tail")
        if inhibit and tail:
            return [inhibit, "--what=idle:sleep", "--who=agentflow", f"--why={WHY}", "--mode=block",
                    tail, f"--pid={pid}", "-f", "/dev/null"]
    return None


def describe(platform: str | None = None) -> str | None:
    """What `holding()` would use here (for `agentflow doctor`), or None."""
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        return "SetThreadExecutionState"
    argv = inhibitor_argv(os.getpid(), platform)
    return os.path.basename(argv[0]) if argv else None


def _execution_state(flags: int) -> bool:
    """Call kernel32's `SetThreadExecutionState(flags)`; True when Windows accepted it (the result is nonzero)."""
    import ctypes

    set_state = ctypes.WinDLL("kernel32", use_last_error=True).SetThreadExecutionState
    set_state.argtypes = [ctypes.c_uint32]
    set_state.restype = ctypes.c_uint32
    return bool(set_state(flags))


@contextlib.contextmanager
def holding(platform: str | None = None) -> Iterator[None]:
    """Keep the machine awake for the `with` block; never raises for the inhibitor's sake."""
    platform = sys.platform if platform is None else platform
    proc: subprocess.Popen | None = None
    windows = False
    if os.environ.get(OFF_ENV, "") not in ("1", "true", "yes"):
        if platform == "win32":
            windows = True
            with contextlib.suppress(Exception):
                _execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        else:
            argv = inhibitor_argv(os.getpid(), platform)
            if argv:
                with contextlib.suppress(OSError, ValueError):
                    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, **platform_compat.detach_options())
    try:
        yield
    finally:
        if windows:
            with contextlib.suppress(Exception):
                _execution_state(ES_CONTINUOUS)
        if proc is not None:
            with contextlib.suppress(OSError):
                proc.terminate()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                proc.wait(timeout=5)
