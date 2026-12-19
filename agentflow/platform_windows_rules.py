"""The Windows backend's pure rules (issue #237, C5).

Nothing here reads a file, the clock, the environment or a process, and nothing calls `ctypes`, so the module imports
and runs on every platform and `test_platform_windows_rules.py` tests it everywhere. Paths are handled with `ntpath`
only. `os` is read only for the `O_*` values inside `open_disposition`, at call time.

`platform_windows` is the one caller of `refused_device`, `owner_only_aces`, `sh_candidates` and `open_disposition`;
`DEGRADED` is also read by the `platform_degraded` event and by `doctor`.
"""

from __future__ import annotations

import ntpath
import os

# C1 names whose Windows guarantee is weaker than the POSIX one (D1). The order is the order of the event's keys.
DEGRADED: tuple[str, ...] = (
    "create_new_in", "unlink_in", "open_in", "open_dir_in", "stat_in", "replace_in", "fsync_dir", "tree_check",
    "process_info", "hangup_signals",
)

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
CREATE_NEW = 1
CREATE_ALWAYS = 2
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
TRUNCATE_EXISTING = 5

# The access bits that let a principal read or change a file: FILE_READ_DATA, FILE_WRITE_DATA, FILE_APPEND_DATA,
# WRITE_DAC, WRITE_OWNER, GENERIC_ALL, GENERIC_WRITE, GENERIC_READ.
READ_WRITE_BITS = 0x1 | 0x2 | 0x4 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000 | 0x80000000

_ACCESS_ALLOWED, _ACCESS_DENIED = 0, 1
_SYSTEM_SID, _ADMINS_SID = "S-1-5-18", "S-1-5-32-544"

_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{n}" for n in range(10)} | {f"LPT{n}" for n in range(10)}
    | {"COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"}
)
_DEVICE_SHARES = frozenset({"pipe", "mailslot"})


def _reserved_component(part: str) -> bool:
    return part.split(".", 1)[0].rstrip(" ").upper() in _RESERVED


def refused_device(path: str) -> bool:
    """Whether the absolute `path` names a device, a pipe or a mailslot rather than a file (C5)."""
    norm = path.replace("/", "\\")
    if norm.startswith("\\\\.\\"):
        return True
    if norm.startswith("\\\\?\\"):
        rest = norm[4:]
        drive_form = len(rest) >= 3 and rest[0].isalpha() and rest[1] == ":" and rest[2] == "\\"
        if not drive_form and rest[:4].upper() != "UNC\\":
            return True
    drive, tail = ntpath.splitdrive(norm)
    if drive.startswith("\\\\") and drive.rstrip("\\").rsplit("\\", 1)[-1].lower() in _DEVICE_SHARES:
        return True
    return any(_reserved_component(part) for part in tail.split("\\") if part)


def owner_only_aces(owner_sid: str, user_sid: str, aces: list[tuple[int, str, int]] | None) -> bool:
    """Whether a DACL, given as `(ace_type, sid, access_mask)` tuples, lets only the user, SYSTEM and Administrators in."""
    if aces is None or owner_sid != user_sid:
        return False
    trusted = {owner_sid, _SYSTEM_SID, _ADMINS_SID}
    for ace_type, sid, mask in aces:
        if ace_type not in (_ACCESS_ALLOWED, _ACCESS_DENIED):
            return False
        if ace_type == _ACCESS_ALLOWED and mask & READ_WRITE_BITS and sid not in trusted:
            return False
    return True


def sh_candidates(git_exe: str) -> list[str]:
    """Where Git for Windows keeps `sh.exe`, judged from the full path of its `git.exe`; the caller checks which exists."""
    folder = ntpath.dirname(git_exe)
    if ntpath.basename(folder).lower() not in ("cmd", "bin"):
        return []
    root = ntpath.dirname(folder)
    return [ntpath.join(root, "usr", "bin", "sh.exe"), ntpath.join(root, "bin", "sh.exe")]


def open_disposition(flags: int) -> tuple[int, int]:
    """`(desired_access, creation_disposition)` for C1's `os.O_*` flag set; `O_APPEND` is not this rule's."""
    mode = flags & (os.O_RDONLY | os.O_WRONLY | os.O_RDWR)
    if mode == os.O_RDWR:
        access = GENERIC_READ | GENERIC_WRITE
    elif mode == os.O_WRONLY:
        access = GENERIC_WRITE
    else:
        access = GENERIC_READ
    if flags & os.O_CREAT and flags & os.O_EXCL:
        return access, CREATE_NEW
    if flags & os.O_CREAT and flags & os.O_TRUNC:
        return access, CREATE_ALWAYS
    if flags & os.O_CREAT:
        return access, OPEN_ALWAYS
    if flags & os.O_TRUNC:
        return access, TRUNCATE_EXISTING
    return access, OPEN_EXISTING
