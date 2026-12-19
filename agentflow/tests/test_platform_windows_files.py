"""The Windows backend's locks and safe opens (issue #237, W2), against the real Windows file calls."""

from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentflow import platform_compat, safeio

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="real Windows file calls")

REPO_ROOT = Path(__file__).resolve().parents[2]

_PRELUDE = (
    f"import sys, time; sys.path.insert(0, {str(REPO_ROOT)!r})\n"
    "from agentflow import platform_compat\n"
)


def _child(code: str, path: Path) -> subprocess.Popen:
    """A `python -I -c` child that runs `code` with `path` bound to the file it works on."""
    script = _PRELUDE + f"path = {str(path)!r}\n" + code
    return subprocess.Popen([sys.executable, "-I", "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True)


def _holder(path: Path, seconds: float | None = None) -> subprocess.Popen:
    """A child that holds the lock on `path` until its stdin closes, or for `seconds`; returns once it holds it."""
    wait = f"time.sleep({seconds})" if seconds is not None else "sys.stdin.readline()"
    proc = _child(f"fd = open(path, 'a')\nplatform_compat.lock(fd)\nprint('locked', flush=True)\n{wait}\n", path)
    assert proc.stdout.readline().strip() == "locked"
    return proc


def _probe(path: Path) -> str:
    """'free' or 'busy': what a second process sees when it tries the lock without waiting."""
    code = (
        "fd = open(path, 'a')\n"
        "try:\n"
        "    platform_compat.lock(fd, blocking=False)\n"
        "    print('free')\n"
        "except BlockingIOError:\n"
        "    print('busy')\n"
    )
    done = _child(code, path)
    out, _ = done.communicate(timeout=60)
    assert done.returncode == 0
    return out.strip()


def _junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def _symlink_or_skip(link: Path, target: Path, *, directory: bool) -> None:
    try:
        os.symlink(target, link, target_is_directory=directory)
    except OSError:
        pytest.skip("creating a symlink needs Developer Mode or admin")


@pytest.mark.parametrize("as_fd", [True, False])
def test_lock_excludes_a_second_process_until_unlock(tmp_path: Path, as_fd: bool) -> None:
    path = tmp_path / "x.lock"
    with open(path, "a") as handle:
        target = handle.fileno() if as_fd else handle
        platform_compat.lock(target)
        assert _probe(path) == "busy"
        platform_compat.unlock(target)
        assert _probe(path) == "free"


def test_lock_works_on_an_append_mode_file_object(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with open(path, "a") as handle:
        handle.write("some text, so the position is not 0")
        handle.flush()
        platform_compat.lock(handle)
        assert _probe(path) == "busy"
        platform_compat.unlock(handle)


def test_closing_the_fd_releases_the_lock(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    platform_compat.lock(fd)
    os.close(fd)
    deadline = time.monotonic() + 5
    while True:  # Windows frees a closed handle's locks a moment later
        other = os.open(path, os.O_RDWR)
        try:
            platform_compat.lock(other, blocking=False)
            return
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)
        finally:
            os.close(other)


def test_lock_nonblocking_raises_blockingioerror_eagain(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with open(path, "a") as first, open(path, "a") as second:
        platform_compat.lock(first)
        with pytest.raises(BlockingIOError) as raised:
            platform_compat.lock(second, blocking=False)
        assert raised.value.errno == errno.EAGAIN
        platform_compat.unlock(first)


def test_a_blocking_lock_waits_past_ten_seconds(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    holder = _holder(path, seconds=11)
    started = time.monotonic()
    with open(path, "a") as handle:
        platform_compat.lock(handle)
        elapsed = time.monotonic() - started
        platform_compat.unlock(handle)
    holder.communicate(timeout=60)
    assert elapsed >= 10.5


def test_a_junction_in_the_last_component_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    _junction(link, real)
    with pytest.raises(OSError) as raised:
        platform_compat.open_nofollow(link, os.O_RDONLY, nonblock=True)
    assert raised.value.errno == errno.ELOOP
    with pytest.raises(safeio.SymlinkRefused):
        safeio.read_bytes(link, 100)


def test_a_junction_in_a_parent_is_refused_and_named(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "f.txt").write_bytes(b"x")
    link = tmp_path / "link"
    _junction(link, real)
    with pytest.raises(OSError) as raised:
        platform_compat.open_nofollow(link / "f.txt", os.O_RDONLY, nonblock=True)
    assert raised.value.errno == errno.ELOOP
    assert raised.value.filename == str(link)


def test_a_symlink_in_the_last_component_and_in_a_parent_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "f.txt").write_bytes(b"x")
    file_link, folder_link = tmp_path / "file-link", tmp_path / "folder-link"
    _symlink_or_skip(file_link, real / "f.txt", directory=False)
    _symlink_or_skip(folder_link, real, directory=True)
    with pytest.raises(OSError) as last:
        platform_compat.open_nofollow(file_link, os.O_RDONLY, nonblock=True)
    assert last.value.errno == errno.ELOOP
    with pytest.raises(OSError) as parent:
        platform_compat.open_nofollow(folder_link / "f.txt", os.O_RDONLY, nonblock=True)
    assert parent.value.errno == errno.ELOOP
    assert parent.value.filename == str(folder_link)


@pytest.mark.parametrize("name", ["NUL", r"\\.\pipe\agentflow-test", r"C:\x\COM1"])
def test_devices_and_pipes_are_refused_before_any_open(name: str) -> None:
    with pytest.raises(OSError) as raised:
        platform_compat.open_nofollow(name, os.O_RDONLY, nonblock=True)
    assert raised.value.errno == errno.ENXIO


def test_a_file_in_a_parent_position_is_enotdir(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"x")
    with pytest.raises(NotADirectoryError) as raised:
        platform_compat.open_nofollow(tmp_path / "f" / "g", os.O_RDONLY, nonblock=True)
    assert raised.value.filename == str(tmp_path / "f")


def test_a_missing_file_and_an_existing_exclusive_create(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        platform_compat.open_nofollow(tmp_path / "missing", os.O_RDONLY, nonblock=True)
    (tmp_path / "there").write_bytes(b"x")
    with pytest.raises(FileExistsError):
        platform_compat.open_nofollow(tmp_path / "there", os.O_WRONLY | os.O_CREAT | os.O_EXCL, nonblock=True)


def test_create_new_in_refuses_an_existing_name_and_a_dangling_junction(tmp_path: Path) -> None:
    (tmp_path / "there").write_bytes(b"x")
    gone = tmp_path / "gone"
    gone.mkdir()
    _junction(tmp_path / "dangling", gone)
    gone.rmdir()
    folder = platform_compat.open_dir_nofollow(tmp_path)
    try:
        for name in ("there", "dangling"):
            with pytest.raises(FileExistsError):
                platform_compat.create_new_in(folder, name, 0o600)
        assert not gone.exists()
    finally:
        os.close(folder)


def test_folder_relative_round_trip(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()
    folder = platform_compat.open_dir_nofollow(tmp_path)
    try:
        fd = platform_compat.create_new_in(folder, "a.tmp", 0o600)
        os.write(fd, b"hi")
        os.close(fd)
        assert platform_compat.stat_in(folder, "a.tmp").st_size == 2
        platform_compat.replace_in(folder, "a.tmp", "a.txt")
        assert not (tmp_path / "a.tmp").exists()
        fd = platform_compat.open_in(folder, "a.txt", os.O_RDONLY, nonblock=True)
        assert os.read(fd, 10) == b"hi"
        os.close(fd)
        sub = platform_compat.open_dir_in(folder, "d")
        assert stat.S_ISDIR(os.fstat(sub).st_mode)
        os.close(sub)
        platform_compat.unlink_in(folder, "a.txt")
        assert not (tmp_path / "a.txt").exists()
    finally:
        os.close(folder)


def test_a_folder_open_refuses_a_file_and_a_junction(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"x")
    real = tmp_path / "real"
    real.mkdir()
    _junction(tmp_path / "link", real)
    with pytest.raises(NotADirectoryError):
        platform_compat.open_dir_nofollow(tmp_path / "f")
    with pytest.raises(OSError) as raised:
        platform_compat.open_dir_nofollow(tmp_path / "link")
    assert raised.value.errno == errno.ELOOP
    folder = platform_compat.open_dir_nofollow(tmp_path)
    try:
        with pytest.raises(OSError) as inside:
            platform_compat.open_dir_in(folder, "link")
        assert inside.value.errno == errno.ELOOP
    finally:
        os.close(folder)


def test_stat_in_identity_matches_os_stat(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"x")
    folder = platform_compat.open_dir_nofollow(tmp_path)
    try:
        seen = platform_compat.stat_in(folder, "f")
    finally:
        os.close(folder)
    real = os.stat(tmp_path / "f")
    assert (seen.st_dev, seen.st_ino) == (real.st_dev, real.st_ino)
    assert seen.st_ino != 0


def test_the_fd_is_binary_and_not_inheritable(tmp_path: Path) -> None:
    path = tmp_path / "f"
    fd = platform_compat.open_nofollow(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600, nonblock=True)
    try:
        assert os.get_inheritable(fd) is False
        os.write(fd, b"a\nb")
    finally:
        os.close(fd)
    assert path.read_bytes() == b"a\nb"
    fd = platform_compat.open_nofollow(path, os.O_RDONLY, nonblock=True)
    try:
        assert os.read(fd, 10) == b"a\nb"
    finally:
        os.close(fd)


def test_truncate_happens_only_after_the_checks(tmp_path: Path) -> None:
    path = tmp_path / "f"
    path.write_bytes(b"old content")
    fd = platform_compat.open_nofollow(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600, nonblock=True)
    os.close(fd)
    assert path.read_bytes() == b""


def test_append_mode_writes_at_the_end(tmp_path: Path) -> None:
    path = tmp_path / "f"
    path.write_bytes(b"one")
    fd = platform_compat.open_nofollow(path, os.O_WRONLY | os.O_APPEND, nonblock=True)
    try:
        os.write(fd, b"two")
    finally:
        os.close(fd)
    assert path.read_bytes() == b"onetwo"


def test_a_mode_without_the_owner_write_bit_creates_a_read_only_file(tmp_path: Path) -> None:
    path = tmp_path / "f"
    fd = platform_compat.open_nofollow(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400, nonblock=True)
    os.write(fd, b"x")
    os.close(fd)
    assert not os.access(path, os.W_OK)
    assert path.read_bytes() == b"x"


def test_open_nonblock_follows_a_junction_but_refuses_nul(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    _junction(link, real)
    fd = platform_compat.open_nonblock(link, os.O_RDONLY)
    try:
        info = os.fstat(fd)
    finally:
        os.close(fd)
    assert stat.S_ISDIR(info.st_mode)
    assert info.st_ino == os.stat(real).st_ino
    with pytest.raises(OSError) as raised:
        platform_compat.open_nonblock("NUL", os.O_RDONLY)
    assert raised.value.errno == errno.ENXIO


def test_a_name_in_a_folder_is_checked_for_devices(tmp_path: Path) -> None:
    folder = platform_compat.open_dir_nofollow(tmp_path)
    try:
        for call in (
            lambda: platform_compat.open_in(folder, "NUL", os.O_RDONLY, nonblock=True),
            lambda: platform_compat.stat_in(folder, "COM1"),
            lambda: platform_compat.unlink_in(folder, "CON"),
            lambda: platform_compat.replace_in(folder, "a", "LPT1"),
        ):
            with pytest.raises(OSError) as raised:
                call()
            assert raised.value.errno == errno.ENXIO
    finally:
        os.close(folder)


def test_fsync_dir_is_a_no_op(tmp_path: Path) -> None:
    assert platform_compat.fsync_dir(tmp_path) is None
    assert platform_compat.fsync_dir(tmp_path / "missing") is None
