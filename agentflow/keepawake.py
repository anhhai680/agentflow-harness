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

Whether to hold on battery is a personal policy (`power.keep_awake_on_battery`, `power.battery_floor_pct`, read by
`power_settings`), decided by the pure rules in `power_rules` from the power source `power_status` reads. By default
the machine is held on AC power only; `describe_policy()` states the policy and the power state for `agentflow doctor`.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator

from agentflow import platform_compat, power_settings, power_status
from agentflow.power_rules import DEFAULT_POLICY, PowerPolicy, PowerStatus, should_hold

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


def _switched_off() -> bool:
    return os.environ.get(OFF_ENV, "") in ("1", "true", "yes")


def _say(line: str) -> None:
    """Write one line to stderr; a failure to write is ignored."""
    power_settings.say(line)


def _policy_or_default(policy: Callable[[], PowerPolicy] | None) -> PowerPolicy:
    """What `policy()` says (`power_settings.current` when None); the default policy if it raises."""
    try:
        return (policy if policy is not None else power_settings.current)()
    except Exception:  # an unreadable setting must not stop a run
        return DEFAULT_POLICY


def _status_or_unknown(status: Callable[[], PowerStatus]) -> PowerStatus:
    """What `status()` says; an unknown power source if it raises."""
    try:
        return status()
    except Exception:  # an unreadable power source is "unknown", which holds
        return PowerStatus("unknown", None)


def describe_policy(platform: str | None = None, *, policy: Callable[[], PowerPolicy] | None = None,
                    status: Callable[[], PowerStatus] | None = None) -> str:
    """The inhibitor, the battery policy and the power state now, in one line (for `agentflow doctor`). Never raises."""
    tool = describe(platform) or "no inhibitor"
    if _switched_off():
        return f"{tool}; keep-awake is off ({OFF_ENV} is set)"

    def read_os() -> PowerStatus:
        return power_status.read_status(platform)

    rules, now = _policy_or_default(policy), _status_or_unknown(status if status is not None else read_os)
    plan = f"on until {rules.battery_floor_pct}%" if rules.keep_awake_on_battery else "off (the machine may sleep on battery)"
    if now.source == "ac":
        state = "AC power"
    elif now.source == "battery":
        level = f"battery {now.percent}%" if now.percent is not None else "battery, level unknown"
        state = f"{level} ({'holding' if should_hold(now, rules)[0] else 'not holding'})"
    else:
        state = "power source unknown"
    return f"{tool}; on battery: {plan}; now: {state}"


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
    if not _switched_off():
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
