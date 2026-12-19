"""Process trees of the Windows backend (issue #237, W2): one named Job Object per spawned tree.

Contract of each name: C1 of the issue #208 spec; mechanism: section 3 of the issue #237 spec (D14, D15, D22, D23, D26).

`spawn_options()` starts a child suspended; `track(proc)` then creates the job `Local\\agentflow-<leader pid>`, sets
`KILL_ON_JOB_CLOSE`, assigns the child and resumes it, so the child never runs outside its job. A `track` that fails at
any step terminates the child: a suspended child is never left behind. This process keeps each job handle (and a handle
on the leader) in `_HELD` until `kill_tree` or until the leader is seen to have exited; closing the job handle ends
whatever the leader left behind. Another process finds the job by its name, which is how `cancel` works.

The tree calls act only on a job found for that PID. There is no fallback to `TerminateProcess` on a bare PID, which
could hit a reused PID.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import signal
import subprocess
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import TypeVar

from agentflow import platform_windows_api as api

__all__ = [
    "REASON_GONE", "REASON_OUR_GROUP", "REASON_NOT_LEADER", "track", "terminate_tree", "kill_tree", "tree_check",
    "job_name", "in_tree", "held_pids", "valid_pid",
]

REASON_GONE = "it is not running (or not ours)"
REASON_OUR_GROUP = "it is in this process's or the runner's process group"
REASON_NOT_LEADER = "it is not the session leader the runner starts each agent as"

_T = TypeVar("_T")
_TRACK_ACCESS = (api.PROCESS_SET_QUOTA | api.PROCESS_TERMINATE | api.SYNCHRONIZE
                 | api.PROCESS_QUERY_LIMITED_INFORMATION)
_RESUME_FAILED = 0xFFFFFFFF

# leader PID -> (job handle, process handle of the leader). Guarded by `_LOCK`: gates run in threads.
_HELD: dict[int, tuple[int, int]] = {}
_LOCK = threading.Lock()


def job_name(pid: int) -> str:
    """The name of the job of the tree `pid` leads (D26). `Local\\` is the logon session's namespace."""
    return f"Local\\agentflow-{pid}"


def valid_pid(pid: int) -> bool:
    """A `DWORD` PID: anything else would be truncated by `ctypes` into another process's PID."""
    return isinstance(pid, int) and 0 < pid < 2**32


def held_pids() -> frozenset[int]:
    """The leader PIDs whose job handles this process holds."""
    with _LOCK:
        return frozenset(_HELD)


# --------------------------------------------------------------------------- the registry


def _close_pair(pair: tuple[int, int]) -> None:
    kernel = api.kernel32()
    for handle in pair:
        kernel.CloseHandle(handle)


def _prune() -> None:
    """Close and forget every held tree whose leader has exited; closing the job ends what the leader left behind."""
    kernel = api.kernel32()
    with _LOCK:
        for pid, pair in list(_HELD.items()):
            if kernel.WaitForSingleObject(pair[1], 0) == api.WAIT_OBJECT_0:
                del _HELD[pid]
                _close_pair(pair)


# --------------------------------------------------------------------------- track


def _create_job(name: str) -> int:
    """A new job with this name. A name that exists already, stale or planted, is an error: no job is ever shared."""
    kernel = api.kernel32()
    ctypes.set_last_error(0)
    job = kernel.CreateJobObjectW(None, name)
    if not job:
        raise api.last_error()
    if ctypes.get_last_error() == api.ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(job)
        raise api.win_error(api.ERROR_ALREADY_EXISTS)
    return job


def _kill_on_close(job: int) -> None:
    info = api.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = api.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = api.kernel32().SetInformationJobObject(job, api.JobObjectExtendedLimitInformation, ctypes.byref(info),
                                                ctypes.sizeof(info))
    if not ok:
        raise api.last_error()


def _resume(pid: int) -> None:
    """Resume every thread of `pid` (`Popen` closed its thread handle), found by a thread snapshot walk."""
    kernel = api.kernel32()
    snapshot = kernel.CreateToolhelp32Snapshot(api.TH32CS_SNAPTHREAD, 0)
    if snapshot in (None, api.INVALID_HANDLE_VALUE):
        raise api.last_error()
    resumed = 0
    with api.closing(snapshot):
        entry = api.THREADENTRY32()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel.Thread32First(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32OwnerProcessID == pid:
                thread = kernel.OpenThread(api.THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                if not thread:
                    raise api.last_error()
                with api.closing(thread):
                    previous = kernel.ResumeThread(thread)
                    while previous not in (0, 1, _RESUME_FAILED):  # more than one suspend: resume until it runs
                        previous = kernel.ResumeThread(thread)
                    if previous == _RESUME_FAILED:
                        raise api.last_error()
                resumed += 1
            more = kernel.Thread32Next(snapshot, ctypes.byref(entry))
    if resumed == 0:
        raise api.win_error(api.ERROR_INVALID_PARAMETER)  # no thread to resume: the child would stay suspended


def track(proc: subprocess.Popen) -> None:
    """Put the suspended child `proc` (started with `spawn_options()`) in its own job, then let it run.

    Any failure terminates the child and raises `OSError`, so no suspended child outlives this call (D22)."""
    _prune()
    kernel = api.kernel32()
    pid = proc.pid
    child = kernel.OpenProcess(_TRACK_ACCESS, False, pid)
    if not child:
        error = api.last_error()
        with contextlib.suppress(OSError):
            proc.kill()  # the Popen's own handle: there is no other way to reach the suspended child
        raise error
    job = None
    try:
        job = _create_job(job_name(pid))
        _kill_on_close(job)
        if not kernel.AssignProcessToJobObject(job, child):
            raise api.last_error()
        _resume(pid)
    except BaseException:
        kernel.TerminateProcess(child, 1)
        kernel.CloseHandle(child)
        if job:
            kernel.CloseHandle(job)
        raise
    with _LOCK:
        _HELD[pid] = (job, child)


# --------------------------------------------------------------------------- terminate, kill


def _open_named(pid: int, access: int) -> int:
    """The job of the tree `pid` leads, opened by name; `ProcessLookupError` when there is none (C1)."""
    if not valid_pid(pid):
        raise ProcessLookupError(errno.ESRCH, "no such process", str(pid))
    ctypes.set_last_error(0)
    job = api.kernel32().OpenJobObjectW(access, False, job_name(pid))
    if job:
        return job
    error = ctypes.get_last_error()
    if error == api.ERROR_FILE_NOT_FOUND:
        raise ProcessLookupError(errno.ESRCH, "no job for this tree", str(pid))
    if error == api.ERROR_ACCESS_DENIED:
        raise PermissionError(errno.EACCES, "access denied to the job of this tree", str(pid))
    raise api.win_error(error)


def _on_job(pid: int, access: int, act: Callable[[int], _T]) -> _T:
    """`act(job handle)` for the tree `pid` leads: the held handle, else the job opened by name and closed again."""
    with _LOCK:
        held = _HELD.get(pid)
        if held is not None:
            return act(held[0])
    job = _open_named(pid, access)
    try:
        return act(job)
    finally:
        api.kernel32().CloseHandle(job)


def terminate_tree(pid: int) -> None:
    """Ask the tree to end: `CTRL_BREAK_EVENT` to its group. With no console to deliver it, nothing happens (D23)."""

    def ask(_job: int) -> None:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.CTRL_BREAK_EVENT)

    _on_job(pid, api.JOB_OBJECT_TERMINATE | api.JOB_OBJECT_QUERY, ask)


def kill_tree(pid: int) -> None:
    """End every process of the tree `pid` leads, at once, and forget this process's handles on it."""
    _prune()
    with _LOCK:
        held = _HELD.pop(pid, None)
    if held is not None:
        try:
            if not api.kernel32().TerminateJobObject(held[0], 1):
                raise api.last_error()
        finally:
            _close_pair(held)
        return

    def end(job: int) -> None:
        if not api.kernel32().TerminateJobObject(job, 1):
            raise api.last_error()

    _on_job(pid, api.JOB_OBJECT_TERMINATE, end)


# --------------------------------------------------------------------------- questions about a tree


def _in_job(process: int, job: int) -> bool | None:
    """Whether `process` is in `job`; None when Windows can't say."""
    result = wintypes.BOOL()
    if not api.kernel32().IsProcessInJob(process, job, ctypes.byref(result)):
        return None
    return bool(result.value)


def _open_query(pid: int | None) -> int | None:
    """A handle on `pid` that can ask about it, or None when there is no such PID or it can't be opened."""
    if pid is None or not valid_pid(pid):
        return None
    return api.kernel32().OpenProcess(api.PROCESS_QUERY_LIMITED_INFORMATION, False, pid) or None


def _running(process: int) -> bool:
    code = wintypes.DWORD()
    return bool(api.kernel32().GetExitCodeProcess(process, ctypes.byref(code))) and code.value == api.STILL_ACTIVE


def in_tree(pid: int, group: int) -> bool:
    """Whether `pid` is in the job of the tree `group` leads. False on any failure."""
    if not valid_pid(group):
        return False
    try:
        process = _open_query(pid)
        if not process:
            return False
        with api.closing(process):
            return bool(_on_job(group, api.JOB_OBJECT_QUERY, lambda job: _in_job(process, job)))
    except OSError:
        return False


def tree_check(pid: int, runner_pid: int | None) -> str | None:
    """None when `pid` leads a tree of its own that holds neither this process nor the runner; else why not.

    Every step that can't be decided gives a reason, so the caller refuses rather than ends the wrong tree."""
    kernel = api.kernel32()
    target = _open_query(pid)
    if not target:
        return REASON_GONE
    with api.closing(target):
        if not _running(target):
            return REASON_GONE
        ctypes.set_last_error(0)
        job = kernel.OpenJobObjectW(api.JOB_OBJECT_QUERY, False, job_name(pid))
        job_error = 0 if job else ctypes.get_last_error()
        with api.closing(job):
            if job_error == api.ERROR_ACCESS_DENIED:
                return REASON_GONE
            if pid in (os.getpid(), runner_pid):
                return REASON_OUR_GROUP
            if not job:
                return REASON_NOT_LEADER  # no job: not a tree the runner started (or one that can't be read)
            if _in_job(kernel.GetCurrentProcess(), job) is not False:
                return REASON_OUR_GROUP
            runner = _open_query(runner_pid)
            with api.closing(runner):
                if runner and _in_job(runner, job) is not False:
                    return REASON_OUR_GROUP  # a runner we can't open is left out, as C1 says
            if _in_job(target, job) is not True:
                return REASON_NOT_LEADER
    return None
