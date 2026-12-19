"""What a Windows run records and refuses at its start (issue #237, §5, C4, D25).

Two small rules, both inert on POSIX:

- `note_degraded(run)` appends one `platform_degraded` event to a run that was just created, naming the C1 guarantees
  that are weaker on Windows (`platform_windows_rules.DEGRADED`). It is audit only: the reducer keeps no field for it.
- `sh_refusal()` is the line `pipeline.start_refusal` returns when a Windows machine has no `sh.exe` next to `git`, so
  the start is refused before any run, worktree, branch or claim exists.

`state` is never imported here: `note_degraded` is generic over the run it is given.
"""

from __future__ import annotations

import sys
from typing import Any, Protocol, TypeVar

from agentflow import platform_compat
from agentflow.platform_windows_rules import DEGRADED

ON_WINDOWS: bool = sys.platform == "win32"  # tests patch it


class _Emits(Protocol):
    def emit(self, type: str, by: str = "runner", **data: Any) -> dict: ...


R = TypeVar("R", bound=_Emits)


def guarantees() -> dict[str, str]:
    """The event's payload: each weaker C1 name marked `degraded`, in `DEGRADED`'s order."""
    return {name: "degraded" for name in DEGRADED}


def note_degraded(run: R) -> R:
    """Record `platform_degraded` on a run just created on Windows. Always returns `run`."""
    if ON_WINDOWS:
        run.emit("platform_degraded", guarantees=guarantees())
    return run


def sh_refusal() -> str | None:
    """Why a Windows start is refused for lack of `sh`, or None (always None on POSIX)."""
    if not ON_WINDOWS:
        return None
    try:
        platform_compat.shell_command("")
    except platform_compat.PlatformUnsupported as exc:
        return str(exc)
    return None
