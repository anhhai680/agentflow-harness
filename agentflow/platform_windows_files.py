"""The file family of the Windows backend (issue #237, W2): locks, safe opens by path, folder-relative names.

Contract of each name: C1 of the issue #208 spec; mechanism: section 3 of the issue #237 spec. Every path that reaches
`CreateFileW` has passed `platform_windows_rules.refused_device` first. A handle is never created inheritable, and every
handle this module opens is closed on each early return (`api.closing`, `ExitStack` or `try ... except`).

The safe open walks the path from the drive root. Each parent is held open until the last open returns, with a share
mode that lacks `FILE_SHARE_DELETE`, so no parent can be renamed or swapped for a junction during the walk. A reparse
point in a parent or in the last component is refused with `ELOOP`; the last component is judged on the handle that
was opened, so there is no gap between the check and the open. `msvcrt` is imported inside each function that uses it.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import ntpath
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO

from agentflow import platform_windows_api as api
from agentflow.platform_windows_rules import (
    CREATE_ALWAYS,
    GENERIC_WRITE,
    OPEN_ALWAYS,
    OPEN_EXISTING,
    TRUNCATE_EXISTING,
    open_disposition,
    refused_device,
)

__all__ = [
    "lock", "unlock", "open_nofollow", "open_nonblock", "open_dir_nofollow", "open_dir_in", "open_in",
    "create_new_in", "unlink_in", "stat_in", "replace_in", "fsync_dir",
]

_POLL_S = 0.05
_ATTRIBUTE_NORMAL = 0x80
_SHARE_ALL = api.FILE_SHARE_READ | api.FILE_SHARE_WRITE | api.FILE_SHARE_DELETE
_SHARE_PARENT = api.FILE_SHARE_READ | api.FILE_SHARE_WRITE  # no FILE_SHARE_DELETE: a held parent can't be renamed
_FOLDER_ACCESS = api.FILE_READ_ATTRIBUTES
_LONG_PATH = 240
# The open never truncates: it truncates after the checks, so a planted link is never truncated. Maps each
# truncating disposition to the one that keeps the data.
_KEEP_DATA = {CREATE_ALWAYS: OPEN_ALWAYS, TRUNCATE_EXISTING: OPEN_EXISTING}


# --------------------------------------------------------------------------- locks


def _fd(target: int | IO) -> int:
    return target if isinstance(target, int) else target.fileno()


def lock(target: int | IO, *, blocking: bool = True) -> None:
    """An exclusive lock on the first byte of the file; `BlockingIOError` when `blocking` is False and another holds it.

    `msvcrt.locking` locks from the current position, so the position is set to 0 first (an append-mode file sits at
    its end) and put back after. `LK_LOCK` gives up after 10 s, so a blocking lock loops on `LK_NBLCK` instead."""
    import msvcrt

    fd = _fd(target)
    here = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        while True:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EDEADLOCK):
                    raise
                if not blocking:
                    raise BlockingIOError(errno.EAGAIN, "the lock is held by another process") from exc
            time.sleep(_POLL_S)
    finally:
        os.lseek(fd, here, os.SEEK_SET)


def unlock(target: int | IO) -> None:
    import msvcrt

    fd = _fd(target)
    here = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.lseek(fd, here, os.SEEK_SET)


# --------------------------------------------------------------------------- the component walk


def _device_error(path: str) -> OSError:
    return OSError(errno.ENXIO, "refusing a device, pipe or mailslot", path)


def _extended(path: str) -> str:
    """`path` in the `\\\\?\\` form when it is long, so a deep path doesn't hit the 260-character limit."""
    if len(path) < _LONG_PATH or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def _create(path: str, access: int, share: int, disposition: int, attributes: int) -> int:
    handle = api.kernel32().CreateFileW(_extended(path), access, share, None, disposition, attributes, None)
    if not handle or handle == api.INVALID_HANDLE_VALUE:
        raise api.last_error(path)
    return handle


def _file_attributes(handle: int, path: str) -> int:
    info = api.BY_HANDLE_FILE_INFORMATION()
    if not api.kernel32().GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise api.last_error(path)
    return info.dwFileAttributes


def _refuse_reparse(handle: int, path: str) -> int:
    attributes = _file_attributes(handle, path)
    if attributes & api.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError(errno.ELOOP, "refusing a symbolic link or junction", path)
    return attributes


def _require_folder(handle: int, path: str) -> None:
    if not _refuse_reparse(handle, path) & api.FILE_ATTRIBUTE_DIRECTORY:
        raise OSError(errno.ENOTDIR, "not a folder", path)


def _require_disk(handle: int, path: str) -> None:
    if api.kernel32().GetFileType(handle) != api.FILE_TYPE_DISK:
        raise OSError(errno.ENXIO, "not a file on a disk", path)


@contextlib.contextmanager
def _held_parents(path: str | Path) -> Iterator[str]:
    """Yield the absolute `path` once every parent, from the drive root down, is open and is a plain folder."""
    raw = os.fspath(path)
    if refused_device(raw):
        raise _device_error(raw)
    text = os.path.abspath(raw)
    if refused_device(text):
        raise _device_error(text)
    drive, tail = ntpath.splitdrive(text)
    root, parts = drive + "\\", [part for part in tail.split("\\") if part]
    attributes = api.FILE_FLAG_BACKUP_SEMANTICS | api.FILE_FLAG_OPEN_REPARSE_POINT
    with contextlib.ExitStack() as held:
        for count in range(len(parts)):
            parent = ntpath.join(root, *parts[:count])
            handle = _create(parent, _FOLDER_ACCESS, _SHARE_PARENT, OPEN_EXISTING, attributes)
            held.enter_context(api.closing(handle))
            _require_folder(handle, parent)
        yield text


def _crt_flags(flags: int, access: int) -> int:
    binary = getattr(os, "O_BINARY", 0)  # without it the CRT fd is text mode and mangles `\n` and 0x1A
    if flags & os.O_APPEND:
        return os.O_APPEND | binary
    return (os.O_RDONLY if access & GENERIC_WRITE == 0 else 0) | binary


def _open_chain(path: str | Path, flags: int, mode: int, *, follow: bool) -> int:
    """The fd for `path` opened as `flags` say, refusing a device and, unless `follow`, a reparse point anywhere."""
    import msvcrt

    access, disposition = open_disposition(flags)
    truncate = disposition in _KEEP_DATA and bool(access & GENERIC_WRITE)
    disposition = _KEEP_DATA.get(disposition, disposition)
    attributes = api.FILE_FLAG_BACKUP_SEMANTICS | (0 if follow else api.FILE_FLAG_OPEN_REPARSE_POINT)
    attributes |= api.FILE_ATTRIBUTE_READONLY if flags & os.O_CREAT and not mode & 0o200 else _ATTRIBUTE_NORMAL
    with _held_parents(path) as text:
        handle = _create(text, access, _SHARE_ALL, disposition, attributes)
        try:
            if not follow:
                _refuse_reparse(handle, text)
            _require_disk(handle, text)
            fd = msvcrt.open_osfhandle(handle, _crt_flags(flags, access))
        except BaseException:
            api.kernel32().CloseHandle(handle)
            raise
    if truncate:
        try:
            os.ftruncate(fd, 0)
        except BaseException:
            os.close(fd)
            raise
    return fd


def _open_folder(path: str | Path) -> int:
    """An fd for the folder at `path`: `ENOTDIR` for anything else, `ELOOP` for a junction or a symlink."""
    import msvcrt

    attributes = api.FILE_FLAG_BACKUP_SEMANTICS | api.FILE_FLAG_OPEN_REPARSE_POINT
    with _held_parents(path) as text:
        handle = _create(text, _FOLDER_ACCESS, _SHARE_ALL, OPEN_EXISTING, attributes)
        try:
            _require_folder(handle, text)
            return msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except BaseException:
            api.kernel32().CloseHandle(handle)
            raise


# --------------------------------------------------------------------------- safe opens by path


def open_nofollow(path: str | Path, flags: int, mode: int = 0o600, *, nonblock: bool) -> int:
    """`os.open` that never follows a reparse point; `nonblock` has no effect (no FIFO can be opened)."""
    return _open_chain(path, flags, mode, follow=False)


def open_nonblock(path: str | Path, flags: int) -> int:
    """`os.open` that follows a reparse point in the last component but still refuses devices."""
    return _open_chain(path, flags, 0o600, follow=True)


def open_dir_nofollow(path: str | Path) -> int:
    return _open_folder(path)


# --------------------------------------------------------------------------- folder-relative names


def _plain(path: str) -> str:
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") else path


def _folder_path(folder_fd: int) -> str:
    """The path of the folder an fd holds, as a plain DOS path."""
    import msvcrt

    handle = msvcrt.get_osfhandle(folder_fd)
    size = 260
    while True:
        buffer = ctypes.create_unicode_buffer(size)
        length = api.kernel32().GetFinalPathNameByHandleW(handle, buffer, size, 0)
        if length == 0:
            raise api.last_error()
        if length < size:
            return _plain(buffer.value)
        size = length + 1


def _in_folder(folder_fd: int, name: str) -> str:
    """`name` joined to the held folder; a device name is refused here, as `_held_parents` refuses it for a path."""
    joined = ntpath.join(_folder_path(folder_fd), name)
    if refused_device(joined):
        raise _device_error(joined)
    return joined


def open_dir_in(folder_fd: int, name: str) -> int:
    return _open_folder(_in_folder(folder_fd, name))


def open_in(folder_fd: int, name: str, flags: int, *, nonblock: bool) -> int:
    return _open_chain(_in_folder(folder_fd, name), flags, 0o600, follow=False)


def create_new_in(folder_fd: int, name: str, mode: int) -> int:
    """Create `name` in the open folder exclusively; `FileExistsError` for anything there, a dangling junction too."""
    return _open_chain(_in_folder(folder_fd, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode, follow=False)


def unlink_in(folder_fd: int, name: str) -> None:
    os.unlink(_in_folder(folder_fd, name))


def stat_in(folder_fd: int, name: str) -> os.stat_result:
    return os.stat(_in_folder(folder_fd, name), follow_symlinks=False)


def replace_in(folder_fd: int, src: str, dst: str) -> None:
    os.replace(_in_folder(folder_fd, src), _in_folder(folder_fd, dst))


def fsync_dir(path: str | Path) -> None:
    """Windows can't flush a folder; a no-op (rated degraded)."""
