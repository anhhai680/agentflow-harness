"""The native Windows backend of the platform seam (issue #237, W2; experimental, D8).

`platform_compat` imports its 26 names from here on `win32`. The contract of each name is C1 of the issue #208 spec and
its Windows mechanism is section 3 of the issue #237 spec. It is built on stdlib `msvcrt` and `ctypes` only, in
families: locks, spawn and process trees (Job Objects), safe opens by path, and the owner-only ACL check.

Windows keeps weaker guarantees than POSIX for some names: `platform_windows_rules.DEGRADED` lists them, every run
records them in a `platform_degraded` event, and `doctor` reports each.

The pure rules (device names, ACL check, `sh.exe` places, open flags) are in `platform_windows_rules`, which imports on
every platform. This module imports on every platform too, so that its parts can be tested where they can run.
"""

from __future__ import annotations

import os
import shutil
from typing import NoReturn

from agentflow.platform_windows_files import (
    create_new_in,
    fsync_dir,
    lock,
    open_dir_in,
    open_dir_nofollow,
    open_in,
    open_nofollow,
    open_nonblock,
    replace_in,
    stat_in,
    unlink_in,
    unlock,
)
from agentflow.platform_windows_jobs import kill_tree, terminate_tree, track, tree_check
from agentflow.platform_windows_procs import detach_options, pid_alive, process_info, rss_mb, spawn_options
from agentflow.platform_windows_rules import sh_candidates

__all__ = [
    "PlatformUnsupported", "lock", "unlock", "spawn_options", "detach_options", "track", "terminate_tree",
    "kill_tree", "pid_alive", "tree_check", "process_info", "rss_mb", "open_nofollow", "open_nonblock",
    "open_dir_nofollow", "open_dir_in", "open_in", "create_new_in", "unlink_in", "stat_in", "replace_in",
    "fsync_dir", "owner_only", "make_owner_only", "hangup_signals", "shell_command",
]

UNSUPPORTED = "native Windows is not supported yet (issue #208); run agentflow under WSL"
NO_SH = "no sh.exe found next to git; install Git for Windows"


class PlatformUnsupported(Exception):
    """Not an `OSError`: call sites that catch one as "someone else holds the lock" must not swallow it (D13)."""


def _not_built(*_args: object, **_kwargs: object) -> NoReturn:
    """Stands in for each name whose family is not built yet; each later task replaces its names."""
    raise PlatformUnsupported(UNSUPPORTED)


owner_only = make_owner_only = _not_built

_sh_lookup: list[str | None] = []  # empty until the lookup ran; then one item, None when there is no `sh.exe`


def _sh() -> str | None:
    """The `sh.exe` that ships with Git for Windows, looked up once per process (a failed lookup is cached too)."""
    if not _sh_lookup:
        git = shutil.which("git")
        _sh_lookup.append(next((path for path in sh_candidates(git) if os.path.isfile(path)), None) if git else None)
    return _sh_lookup[0]


def hangup_signals() -> tuple[int, ...]:
    """Windows has no `SIGHUP`, so there is nothing to ignore (degraded, D1)."""
    return ()


def shell_command(command: str) -> tuple[str | list[str], bool]:
    """A gate or hook command as `sh -c` under Git for Windows' `sh.exe`; with none, `PlatformUnsupported`."""
    sh = _sh()
    if sh is None:
        raise PlatformUnsupported(NO_SH)
    return [sh, "-c", command], False
