"""The POSIX backend of the platform seam (issue #208, W1): the calls the engine made inline, moved here as is.

Engine modules never import this file: they call `agentflow.platform_compat`, which re-exports these names. Every call
reaches the stdlib through its module (`fcntl.flock`, `os.killpg`, ...), never `from os import killpg`, so a test that
patches `os.killpg` still works. Contract and per-name behaviour: C1 of the issue #208 spec.
"""

from __future__ import annotations

import fcntl
import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import IO

__all__ = [
    "PlatformUnsupported", "lock", "unlock", "spawn_options", "detach_options", "track", "terminate_tree",
    "kill_tree", "pid_alive", "tree_check", "process_info", "rss_mb", "open_nofollow", "open_nonblock",
    "open_dir_nofollow", "open_dir_in", "open_in", "create_new_in", "unlink_in", "stat_in", "replace_in",
    "fsync_dir", "owner_only", "make_owner_only", "hangup_signals", "shell_command",
]

REASON_GONE = "it is not running (or not ours)"
REASON_OUR_GROUP = "it is in this process's or the runner's process group"
REASON_NOT_LEADER = "it is not the session leader the runner starts each agent as"

_DIGITS = re.compile(r"[0-9]{1,15}")


class PlatformUnsupported(Exception):
    """Raised by the `win32` stub in `platform_compat`. Never raised here; defined so every backend has the name."""


# --------------------------------------------------------------------------- locks


def lock(target: int | IO, *, blocking: bool = True) -> None:
    """An exclusive advisory lock on the whole file; `BlockingIOError` when `blocking` is False and another holds it."""
    fcntl.flock(target, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock(target: int | IO) -> None:
    fcntl.flock(target, fcntl.LOCK_UN)


# --------------------------------------------------------------------------- process trees


def spawn_options() -> dict[str, object]:
    """`Popen` keywords that start a child as the leader of a tree this process ends with `terminate_tree`."""
    return {"start_new_session": True}


def detach_options() -> dict[str, object]:
    """`Popen` keywords that start a child in its own session, free to outlive this process."""
    return {"start_new_session": True}


def track(proc: subprocess.Popen) -> None:
    """Called right after a spawn that used `spawn_options()`. Nothing to do on POSIX."""


def terminate_tree(pid: int) -> None:
    os.killpg(pid, signal.SIGTERM)


def kill_tree(pid: int) -> None:
    os.killpg(pid, signal.SIGKILL)


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def tree_check(pid: int, runner_pid: int | None) -> str | None:
    """None when `pid` leads its own tree and is outside this process's tree and the runner's; else why not."""
    try:
        sid, group = os.getsid(pid), os.getpgid(pid)
    except (ProcessLookupError, PermissionError):
        return REASON_GONE
    runner_group = None
    if runner_pid is not None:
        try:
            runner_group = os.getpgid(runner_pid)
        except OSError:
            runner_group = None
    if group in (os.getpgrp(), runner_group):
        return REASON_OUR_GROUP
    if sid != pid or group != pid:
        return REASON_NOT_LEADER
    return None


def process_info(pid: int) -> tuple[float, str] | None:
    """`(start time as epoch seconds, command line)` of `pid`, or None when `ps` cannot say. `-ww` and no `COLUMNS`:
    procps `ps` cuts its last column to `$COLUMNS` even into a pipe, which would hide the agent's command."""
    env = {key: value for key, value in os.environ.items() if key != "COLUMNS"}
    try:
        done = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "lstart=", "-o", "command="], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env={**env, "LC_ALL": "C"}, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    parts = done.stdout.strip().split(None, 5)
    if done.returncode != 0 or len(parts) < 6:
        return None
    try:
        started = time.mktime(time.strptime(" ".join(parts[:5]), "%a %b %d %H:%M:%S %Y"))
    except (ValueError, OverflowError):
        return None
    return started, parts[5]


def rss_mb(pid: int, group: int, *, env: dict[str, str], timeout_s: float) -> float | None:
    """The resident size of `pid` in MiB, or None when `ps` gives no number or `pid` is not in process group `group`."""
    try:
        out = subprocess.run(["ps", "-o", "rss=,pgid=", "-p", str(pid)], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    fields = out.stdout.split()
    if len(fields) != 2 or not all(_DIGITS.fullmatch(f) for f in fields) or int(fields[1]) != group:
        return None
    return int(fields[0]) / 1024


# --------------------------------------------------------------------------- safe opens


def open_nofollow(path: str | Path, flags: int, mode: int = 0o600, *, nonblock: bool) -> int:
    """`os.open` that never follows a symlink in the last component; `nonblock` keeps a FIFO from hanging the open."""
    extra = os.O_NOFOLLOW | (os.O_NONBLOCK if nonblock else 0)
    return os.open(path, flags | extra, mode)


def open_nonblock(path: str | Path, flags: int) -> int:
    """`os.open` that follows a symlink but never blocks on a FIFO."""
    return os.open(path, flags | os.O_NONBLOCK)


def open_dir_nofollow(path: str | Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def open_dir_in(folder_fd: int, name: str) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder_fd)


def open_in(folder_fd: int, name: str, flags: int, *, nonblock: bool) -> int:
    extra = os.O_NOFOLLOW | (os.O_NONBLOCK if nonblock else 0)
    return os.open(name, flags | extra, dir_fd=folder_fd)


def create_new_in(folder_fd: int, name: str, mode: int) -> int:
    """Create `name` in the open folder exclusively; `FileExistsError` for anything there, a dangling symlink too."""
    return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=folder_fd)


def unlink_in(folder_fd: int, name: str) -> None:
    os.unlink(name, dir_fd=folder_fd)


def stat_in(folder_fd: int, name: str) -> os.stat_result:
    return os.stat(name, dir_fd=folder_fd, follow_symlinks=False)


def replace_in(folder_fd: int, src: str, dst: str) -> None:
    os.replace(src, dst, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)


def fsync_dir(path: str | Path) -> None:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# --------------------------------------------------------------------------- owner, signals, shell


def owner_only(info: os.stat_result, path: Path) -> bool:
    """True when the file belongs to the current user and only they can read or write it (`path` is for W2's ACL)."""
    return info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600


def make_owner_only(path: Path, *, directory: bool) -> None:
    os.chmod(path, 0o700 if directory else 0o600)


def hangup_signals() -> tuple[int, ...]:
    return (signal.SIGHUP,)


def shell_command(command: str) -> tuple[str | list[str], bool]:
    """The `args` and `shell` values for `Popen` or `run`."""
    return command, True
