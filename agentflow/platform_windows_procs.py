"""Spawn options, liveness and process facts of the Windows backend (issue #237, W2).

Contract of each name: C1 of the issue #208 spec; mechanism: section 3 of the issue #237 spec (D16, D24). The process
trees themselves (jobs, `track`, `terminate_tree`, `kill_tree`, `tree_check`) are in `platform_windows_jobs`.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from agentflow import platform_windows_api as api
from agentflow import platform_windows_jobs as jobs

__all__ = ["spawn_options", "detach_options", "pid_alive", "process_info", "rss_mb"]

_MIB = 1024 * 1024


def spawn_options() -> dict[str, object]:
    """`Popen` keywords that start a child suspended, as the leader of a group, for `track` to put in a job."""
    return {"creationflags": api.CREATE_SUSPENDED | api.CREATE_NEW_PROCESS_GROUP}


def detach_options() -> dict[str, object]:
    """`Popen` keywords that start a child with no console and its own group, in no job, free to outlive this process."""
    return {"creationflags": api.CREATE_NEW_PROCESS_GROUP | api.DETACHED_PROCESS}


def _open(pid: int, access: int) -> tuple[int | None, int]:
    """`(handle, 0)` or `(None, the Windows error)`."""
    handle = api.kernel32().OpenProcess(access, False, pid)
    return (handle, 0) if handle else (None, ctypes.get_last_error())


def pid_alive(pid: int) -> bool:
    """Whether `pid` is a running process. No such process is False, access denied is True (it exists); any other
    failure raises its `OSError`, as C1 requires."""
    if not jobs.valid_pid(pid):
        return False
    ctypes.set_last_error(0)
    handle, error = _open(pid, api.PROCESS_QUERY_LIMITED_INFORMATION | api.SYNCHRONIZE)
    can_wait = handle is not None
    if error == api.ERROR_ACCESS_DENIED:
        handle, error = _open(pid, api.PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        if error == api.ERROR_INVALID_PARAMETER:
            return False
        if error == api.ERROR_ACCESS_DENIED:
            return True
        raise api.win_error(error)
    kernel = api.kernel32()
    with api.closing(handle):
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            raise api.last_error()
        if code.value != api.STILL_ACTIVE:
            return False
        # A process that exited with code 259 reads as still active, but its handle is signalled.
        return not (can_wait and kernel.WaitForSingleObject(handle, 0) == api.WAIT_OBJECT_0)


def process_info(pid: int) -> tuple[float, str | None] | None:
    """`(start time as epoch seconds, None)`: the command line isn't read on Windows (D16, D24). None on any failure."""
    if not jobs.valid_pid(pid):
        return None
    try:
        handle = api.kernel32().OpenProcess(api.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        with api.closing(handle):
            created, exited, kernel_time, user_time = (api.FILETIME() for _ in range(4))
            if not api.kernel32().GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                                  ctypes.byref(kernel_time), ctypes.byref(user_time)):
                return None
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
            return api.filetime_to_epoch(ticks), None
    except (OSError, ctypes.ArgumentError):
        return None


def rss_mb(pid: int, group: int, *, env: dict[str, str], timeout_s: float) -> float | None:
    """The working set of `pid` in MiB, or None when `pid` is not in the job of the tree `group` leads or Windows gives
    no number. `env` and `timeout_s` are kept for C1: nothing is spawned here."""
    try:
        if not jobs.in_tree(pid, group):
            return None
        handle = api.kernel32().OpenProcess(api.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        with api.closing(handle):
            counters = api.PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            if not api.psapi().GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return None
            return counters.WorkingSetSize / _MIB
    except (OSError, ctypes.ArgumentError):
        return None
