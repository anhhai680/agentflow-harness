"""The platform seam (issue #208): every call that is POSIX-only goes through this module.

Engine modules do `from agentflow import platform_compat` and call `platform_compat.<name>(...)`, never a backend
directly. The facade picks one backend at import and holds no logic beyond that choice:

- not `win32`: `agentflow.platform_posix`, the code the engine used to run inline, moved as is.
- `win32`: in W1 a stub whose every function raises `PlatformUnsupported`, so importing the engine and `flow.py --help`
  still work on Windows. W2 replaces the stub with `agentflow.platform_windows`.

`test_invariants.py` rule 5 fails an engine module that makes one of these calls itself. The contract of each name
is C1 of the issue #208 spec.
"""

from __future__ import annotations

import sys
from typing import NoReturn

if sys.platform != "win32":
    from agentflow.platform_posix import (
        PlatformUnsupported,
        create_new_in,
        detach_options,
        fsync_dir,
        hangup_signals,
        kill_tree,
        lock,
        make_owner_only,
        open_dir_in,
        open_dir_nofollow,
        open_in,
        open_nofollow,
        open_nonblock,
        owner_only,
        pid_alive,
        process_info,
        replace_in,
        rss_mb,
        shell_command,
        spawn_options,
        stat_in,
        terminate_tree,
        track,
        tree_check,
        unlink_in,
        unlock,
    )
else:
    UNSUPPORTED = "native Windows is not supported yet (issue #208); run agentflow under WSL"

    class PlatformUnsupported(Exception):
        """Not an `OSError`: call sites that catch one as "someone else holds the lock" must not swallow it (D13)."""

    def _unsupported(*_args: object, **_kwargs: object) -> NoReturn:
        raise PlatformUnsupported(UNSUPPORTED)

    lock = unlock = spawn_options = detach_options = track = terminate_tree = kill_tree = _unsupported
    pid_alive = tree_check = process_info = rss_mb = open_nofollow = open_nonblock = _unsupported
    open_dir_nofollow = open_dir_in = open_in = create_new_in = unlink_in = stat_in = replace_in = _unsupported
    fsync_dir = owner_only = make_owner_only = hangup_signals = shell_command = _unsupported

__all__ = [
    "PlatformUnsupported", "lock", "unlock", "spawn_options", "detach_options", "track", "terminate_tree",
    "kill_tree", "pid_alive", "tree_check", "process_info", "rss_mb", "open_nofollow", "open_nonblock",
    "open_dir_nofollow", "open_dir_in", "open_in", "create_new_in", "unlink_in", "stat_in", "replace_in",
    "fsync_dir", "owner_only", "make_owner_only", "hangup_signals", "shell_command",
]
