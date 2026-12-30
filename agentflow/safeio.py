"""File writes that never follow a symlink, for files the runner writes where someone else may have planted one.

`write_text` and `open_append` open the final path component with `O_NOFOLLOW`, so a symlink there raises
`SymlinkRefused` (an `OSError`) instead of writing through it; `ensure_dir` refuses a symlinked directory.
`replace_file` (used for the agent workspace, where the agent may plant anything) removes whatever is at
the path first and creates the file new and exclusive. `write_new` creates a file only where nothing is yet
(`agentflow init` writes the pack with it, so it never overwrites one). `read_bytes` reads a regular file without
following a symlink, up to a size limit, and `read_tail` the last bytes of one (a log that is still being written).
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import TextIO

from agentflow import platform_compat

FILE_MODE = 0o600


class SymlinkRefused(OSError):
    """The runner will not write through (or read via) a symlink at this path."""


def _refused(path: Path, exc: OSError | None = None) -> SymlinkRefused:
    err = SymlinkRefused(errno.ELOOP, f"refusing to follow a symlink at {path}")
    if exc is not None:
        err.__cause__ = exc
    return err


def ensure_dir(path: Path) -> Path:
    """Create `path` (and its parents) as real directories; `SymlinkRefused` if `path` is a symlink."""
    path = Path(path)
    if path.is_symlink():
        raise _refused(path)
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise _refused(path)
    return path


def _open(path: Path, flags: int) -> int:
    """`os.open` without following a symlink, and without blocking: a FIFO planted at `path` would otherwise hang
    the open until someone opened its other end (`O_NONBLOCK` means nothing for a regular file)."""
    try:
        return platform_compat.open_nofollow(path, flags, FILE_MODE, nonblock=True)
    except OSError as exc:
        if exc.errno == errno.ELOOP or path.is_symlink():
            raise _refused(path, exc) from exc
        raise


def _regular(fd: int, path: Path) -> None:
    """Close `fd` and raise `ValueError` unless it is a regular file (not a FIFO, a device or a socket)."""
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError(f"{path} is not a regular file")


def write_text(path: Path, text: str) -> Path:
    """Write `text`'s own UTF-8 bytes to `path` from scratch (truncating), refusing a symlink at `path` or its folder,
    and anything at `path` that is not a regular file (`ValueError`; a FIFO with no reader is an `OSError`, never a
    hang)."""
    path = Path(path)
    ensure_dir(path.parent)
    fd = _open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    _regular(fd, path)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:  # callers compare the bytes: no `\r\n` on Windows
        handle.write(text)
    return path


def write_new(path: Path, text: str, mode: int = 0o644) -> Path:
    """Create `path` holding `text`, exclusively: `FileExistsError` when anything is already there (a file, a
    folder, a symlink, even a dangling one), `SymlinkRefused` when its folder is a symlink. The file is opened
    relative to its folder, itself opened without following a symlink, so the folder can't be swapped for a
    link between the check and the write. A write that fails part way removes the file it created."""
    path = Path(path)
    ensure_dir(path.parent)
    try:
        folder = platform_compat.open_dir_nofollow(path.parent)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR) or path.parent.is_symlink():
            raise _refused(path.parent, exc) from exc
        raise
    try:
        fd = platform_compat.create_new_in(folder, path.name, mode)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
        except BaseException:
            try:
                platform_compat.unlink_in(folder, path.name)
            except OSError:
                pass
            raise
    finally:
        os.close(folder)
    return path


def open_append(path: Path) -> TextIO:
    """`path` opened for appending text (its `name` is the path), refusing a symlink at `path` or its folder."""
    path = Path(path)
    ensure_dir(path.parent)
    return open(path, "a", encoding="utf-8", opener=lambda name, flags: _open(Path(name), flags))


def replace_file(path: Path, data: bytes) -> None:
    """Put `data` at `path` as a new regular file, whatever was there (a symlink, a file, a folder)."""
    path = Path(path)
    remove(path)
    fd = _open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def remove(path: Path) -> None:
    """Remove whatever is at `path` without following it (a folder goes with its contents)."""
    path = Path(path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(info.st_mode):
        for child in path.iterdir():
            remove(child)
        path.rmdir()
    else:
        path.unlink()


def read_bytes(path: Path, limit: int) -> bytes | None:
    """The bytes of the regular file at `path`, or None when it is missing. `SymlinkRefused` for a symlink;
    `ValueError` when it is not a regular file or is larger than `limit`."""
    path = Path(path)
    try:
        fd = _open(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path} is not a regular file")
        if info.st_size > limit:
            raise ValueError(f"{path} is larger than {limit} bytes")
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path} is larger than {limit} bytes")
    return data


def read_tail(path: Path, limit: int) -> bytes | None:
    """The last `limit` bytes of the regular file at `path` (all of it when it is smaller), or None when it is
    missing. `SymlinkRefused` for a symlink; `ValueError` when it is not a regular file. It never blocks: the file is
    opened with `O_NONBLOCK`, so a FIFO planted there is refused, not waited on."""
    path = Path(path)
    try:
        fd = _open(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path} is not a regular file")
        limit = max(0, limit)
        handle.seek(max(0, info.st_size - limit))
        return handle.read(limit)
