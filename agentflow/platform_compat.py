"""The platform seam (issue #208): every call that is POSIX-only goes through this module.

Engine modules do `from agentflow import platform_compat` and call `platform_compat.<name>(...)`, never a backend
directly. The facade picks one backend at import and holds no logic beyond that choice:

- not `win32`: `agentflow.platform_posix`, the code the engine used to run inline, moved as is.
- `win32`: `agentflow.platform_windows` (issue #237, experimental), on stdlib `msvcrt` and `ctypes`.

`test_invariants.py` rule 5 fails an engine module that makes one of these calls itself. The contract of each name
is C1 of the issue #208 spec.
"""

from __future__ import annotations

import sys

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
    from agentflow.platform_windows import (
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

__all__ = [
    "PlatformUnsupported", "lock", "unlock", "spawn_options", "detach_options", "track", "terminate_tree",
    "kill_tree", "pid_alive", "tree_check", "process_info", "rss_mb", "open_nofollow", "open_nonblock",
    "open_dir_nofollow", "open_dir_in", "open_in", "create_new_in", "unlink_in", "stat_in", "replace_in",
    "fsync_dir", "owner_only", "make_owner_only", "hangup_signals", "shell_command",
]
