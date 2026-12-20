"""The Windows guarantee rows `doctor` prints (issue #238, C6, D27-D33).

`report` is pure: it turns the run's `platform_degraded` payload (`platform_run.guarantees()`, the one source of the
levels), the `sh` that gates run under and the reason it is missing into `(name, status, detail, fix)` rows. `rows()` is
the one reader: on Windows it looks up `sh` and calls `report`; elsewhere it returns no rows. `doctor` wraps each row in
its own `Check`; this module never imports `doctor`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, NamedTuple

from agentflow import platform_compat, platform_run

Row = tuple[str, Literal["ok", "warn", "fail"], str, str]  # (name, status, detail, fix)

LABEL_FIX = "WSL gives every guarantee in full; see playbook §12, Windows"
WSL_FIX = "nothing to do: WSL gives this guarantee in full (playbook §12, Windows)"
WEAKER = "weaker than on POSIX; the run's platform_degraded event names it"
INSTALL_SH = "install Git for Windows (https://gitforwindows.org) and keep `git` on PATH; runs are refused until then"

LABEL: Row = ("platform", "warn", "Windows support: experimental", LABEL_FIX)


class Guarantee(NamedTuple):
    name: str
    c1: tuple[str, ...]
    degraded: str
    fix: str
    full: str


ROWS: tuple[Guarantee, ...] = (
    Guarantee("locks", ("lock", "unlock"), WEAKER, WSL_FIX, "`msvcrt.locking` on byte 0 of each lock file"),
    Guarantee(
        "process trees",
        ("spawn_options", "track", "terminate_tree", "kill_tree", "detach_options", "pid_alive", "rss_mb"),
        WEAKER, WSL_FIX, "each agent, gate and worker runs in a Job Object that ends as one",
    ),
    Guarantee(
        "safe opens", ("open_nofollow", "open_dir_nofollow", "open_nonblock"), WEAKER, WSL_FIX,
        "reparse points, devices and pipes are refused in every path component",
    ),
    Guarantee(
        "folder-relative files",
        ("create_new_in", "unlink_in", "open_in", "open_dir_in", "stat_in", "replace_in"),
        "no `dir_fd`: a parent folder swapped for a junction between the check and the write is not caught",
        WSL_FIX, "each file is opened relative to its pinned parent folder",
    ),
    Guarantee(
        "directory fsync", ("fsync_dir",),
        "a no-op: NTFS journals metadata, but a crash may lose a name just created",
        WSL_FIX, "each new name is synced to disk with its folder",
    ),
    Guarantee(
        "owner-only files", ("owner_only", "make_owner_only"), WEAKER, WSL_FIX,
        "the owner SID and a DACL that lets in only the owner, SYSTEM and Administrators",
    ),
    Guarantee(
        "cancel identity", ("tree_check", "process_info"),
        "`cancel` checks job membership and the start time; the command line is not read",
        WSL_FIX, "`cancel` checks the process's command line and start time",
    ),
    Guarantee(
        "hangup", ("hangup_signals",), "no SIGHUP: closing the console can end a foreground runner",
        "start long runs with `agentflow run --detach` (or `resume --detach`)",
        "the runner ignores SIGHUP, so closing the terminal does not end it",
    ),
    Guarantee("gate shell", ("shell_command",), "", INSTALL_SH, "runs gate and condition commands"),
)


def _gate_shell(g: Guarantee, sh: str | None, refusal: str | None) -> Row:
    if refusal is not None:
        return (g.name, "fail", f"unavailable: {refusal}", g.fix)
    if sh is not None:
        return (g.name, "ok", f"full: {sh} {g.full}", "")
    raise ValueError("report needs sh or refusal")


def report(guarantees: Mapping[str, str], sh: str | None, refusal: str | None) -> list[Row]:
    """The label row, then one row per guarantee in `ROWS` order."""
    out: list[Row] = [LABEL]
    for g in ROWS:
        if g.name == "gate shell":
            out.append(_gate_shell(g, sh, refusal))
            continue
        values = {guarantees.get(n) for n in g.c1}
        if "unavailable" in values:
            out.append((g.name, "fail", f"unavailable: {g.degraded}", g.fix))
        elif "degraded" in values:
            out.append((g.name, "warn", f"degraded: {g.degraded}", g.fix))
        else:
            out.append((g.name, "ok", f"full: {g.full}", ""))
    return out


def rows() -> list[Row]:
    """The rows `doctor` adds: none off Windows, else `report` of the machine's own `sh` and levels."""
    if not platform_run.ON_WINDOWS:
        return []
    sh: str | None = None
    refusal: str | None = None
    try:
        argv, _ = platform_compat.shell_command("")
    except platform_compat.PlatformUnsupported as exc:
        refusal = str(exc)
    else:
        sh = argv[0] if isinstance(argv, list) else None
    return report(platform_run.guarantees(), sh, refusal)
