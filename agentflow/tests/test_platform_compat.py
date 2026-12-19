"""The platform seam (issue #208, W1; #237, W2): the POSIX backend's behaviour, the facade's export list and `win32` pick."""

from __future__ import annotations

import ast
import errno
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agentflow import platform_compat

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED = [
    "PlatformUnsupported", "lock", "unlock", "spawn_options", "detach_options", "track", "terminate_tree",
    "kill_tree", "pid_alive", "tree_check", "process_info", "rss_mb", "open_nofollow", "open_nonblock",
    "open_dir_nofollow", "open_dir_in", "open_in", "create_new_in", "unlink_in", "stat_in", "replace_in",
    "fsync_dir", "owner_only", "make_owner_only", "hangup_signals", "shell_command",
]
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX backend")


@pytest.fixture
def spawn():
    """`spawn(args, **kw)` starts a child and always kills and reaps it at teardown."""
    children: list[subprocess.Popen] = []

    def start(args, **kwargs):
        proc = subprocess.Popen(args, **kwargs)
        children.append(proc)
        return proc

    try:
        yield start
    finally:
        for proc in children:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()


def _reaped_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _held_elsewhere(path: Path) -> bool:
    """Whether a separate process fails to take a non-blocking exclusive flock on `path`."""
    code = ("import fcntl, os, sys\n"
            f"fd = os.open({str(path)!r}, os.O_RDWR)\n"
            "try:\n"
            "    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "except OSError:\n"
            "    sys.exit(1)\n")
    return subprocess.run([sys.executable, "-c", code], check=False).returncode != 0


def _wait_gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not platform_compat.pid_alive(pid):
            return True
        time.sleep(0.05)
    return not platform_compat.pid_alive(pid)


def _posix_all() -> list[str]:
    """`platform_posix.__all__`, read from the source: that module cannot import on Windows (it needs `fcntl`)."""
    tree = ast.parse((REPO_ROOT / "agentflow" / "platform_posix.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "__all__")


# --------------------------------------------------------------------------- the export list


def test_export_lists_match() -> None:
    from agentflow import platform_windows

    assert platform_compat.__all__ == platform_windows.__all__ == _posix_all() == EXPECTED
    for name in EXPECTED:
        assert hasattr(platform_compat, name) and hasattr(platform_windows, name), name


def test_windows_platform_unsupported_is_not_an_oserror() -> None:
    from agentflow import platform_windows

    assert issubclass(platform_windows.PlatformUnsupported, Exception)
    assert not issubclass(platform_windows.PlatformUnsupported, OSError)


@posix_only
def test_platform_unsupported_is_not_an_oserror() -> None:
    assert issubclass(platform_compat.PlatformUnsupported, Exception)
    assert not issubclass(platform_compat.PlatformUnsupported, OSError)


def test_shell_command_uses_sh_or_raises_the_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentflow import platform_windows

    monkeypatch.setattr(platform_windows, "_sh", lambda: None)
    with pytest.raises(platform_windows.PlatformUnsupported) as raised:
        platform_windows.shell_command("x")
    assert str(raised.value) == platform_windows.NO_SH == "no sh.exe found next to git; install Git for Windows"
    sh = r"C:\Git\usr\bin\sh.exe"
    monkeypatch.setattr(platform_windows, "_sh", lambda: sh)
    assert platform_windows.shell_command("test -f x") == ([sh, "-c", "test -f x"], False)
    assert platform_windows.hangup_signals() == ()


def test_sh_is_looked_up_once_and_a_miss_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    from agentflow import platform_windows

    calls: list[str] = []
    monkeypatch.setattr(platform_windows, "_sh_lookup", [])
    monkeypatch.setattr(shutil, "which", lambda name: calls.append(name))  # no git on the PATH
    assert platform_windows._sh() is None
    assert platform_windows._sh() is None
    assert calls == ["git"]


def test_sh_takes_the_first_candidate_that_is_a_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import shutil

    from agentflow import platform_windows

    root = tmp_path / "Git"
    (root / "cmd").mkdir(parents=True)
    (root / "bin").mkdir()
    (root / "bin" / "sh.exe").write_text("", encoding="utf-8")  # only the second candidate exists
    monkeypatch.setattr(platform_windows, "_sh_lookup", [])
    monkeypatch.setattr(shutil, "which", lambda name: str(root / "cmd" / "git.exe"))
    monkeypatch.setattr(platform_windows, "sh_candidates", lambda git: [
        str(root / "usr" / "bin" / "sh.exe"), str(root / "bin" / "sh.exe")])
    assert platform_windows._sh() == str(root / "bin" / "sh.exe")


@posix_only
def test_win32_facade_picks_the_windows_backend() -> None:
    code = f"""
import ctypes, ctypes.wintypes, getpass, json, shutil, subprocess, sys, tempfile, threading, traceback  # stdlib modules that look at sys.platform
sys.path.insert(0, {str(REPO_ROOT)!r})
sys.modules["fcntl"] = None
sys.modules["msvcrt"] = None
sys.platform = "win32"
import agentflow.events, agentflow.flow
from agentflow import platform_compat, platform_windows
for name in {EXPECTED!r}:
    assert getattr(platform_compat, name) is getattr(platform_windows, name), name
assert "agentflow.platform_posix" not in sys.modules
print("ok")
"""
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=REPO_ROOT,
                          timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ok"


# --------------------------------------------------------------------------- locks


@posix_only
@pytest.mark.parametrize("as_fd", [True, False])
def test_lock_excludes_a_second_holder_until_unlock(tmp_path: Path, as_fd: bool) -> None:
    path = tmp_path / "f.lock"
    if as_fd:
        target = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    else:
        target = open(path, "w", encoding="utf-8")
    try:
        platform_compat.lock(target)
        assert _held_elsewhere(path)
        platform_compat.unlock(target)
        assert not _held_elsewhere(path)
    finally:
        if as_fd:
            os.close(target)
        else:
            target.close()


@posix_only
def test_closing_the_fd_releases_the_lock(tmp_path: Path) -> None:
    path = tmp_path / "f.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    platform_compat.lock(fd)
    assert _held_elsewhere(path)
    os.close(fd)
    assert not _held_elsewhere(path)


@posix_only
def test_lock_nonblocking_raises_blockingioerror(tmp_path: Path) -> None:
    path = tmp_path / "f.lock"
    first = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    second = os.open(path, os.O_RDWR)
    try:
        platform_compat.lock(first)
        with pytest.raises(BlockingIOError):
            platform_compat.lock(second, blocking=False)
    finally:
        os.close(first)
        os.close(second)


# --------------------------------------------------------------------------- processes


@posix_only
def test_pid_alive() -> None:
    assert platform_compat.pid_alive(os.getpid()) is True
    assert platform_compat.pid_alive(_reaped_pid()) is False


@posix_only
def test_kill_tree_ends_child_and_grandchild(spawn) -> None:
    child = spawn(["sh", "-c", "sleep 60 & echo $!; wait"], stdout=subprocess.PIPE, text=True,
                  **platform_compat.spawn_options())
    grandchild = int(child.stdout.readline())
    assert platform_compat.pid_alive(grandchild)
    platform_compat.kill_tree(child.pid)
    child.wait(timeout=5)
    assert platform_compat.pid_alive(child.pid) is False
    assert _wait_gone(grandchild)


@posix_only
def test_terminate_tree_sends_sigterm(spawn, tmp_path: Path) -> None:
    marker = tmp_path / "got-term"
    code = ("import signal, sys, time\n"
            f"def handler(signum, frame):\n    open({str(marker)!r}, 'w').write('term'); sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, handler)\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n")
    child = spawn([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, **platform_compat.spawn_options())
    assert child.stdout.readline().strip() == "ready"
    platform_compat.terminate_tree(child.pid)
    child.wait(timeout=5)
    assert marker.read_text(encoding="utf-8") == "term"


@posix_only
def test_detach_options_starts_a_new_session_that_survives(spawn) -> None:
    detached = spawn(SLEEPER, **platform_compat.detach_options())
    assert os.getsid(detached.pid) == detached.pid
    other = spawn(SLEEPER, **platform_compat.spawn_options())
    platform_compat.kill_tree(other.pid)
    other.wait(timeout=5)
    assert detached.poll() is None
    assert platform_compat.pid_alive(detached.pid)


@posix_only
def test_tree_check_reasons(spawn) -> None:
    from agentflow import platform_posix

    assert platform_compat.tree_check(_reaped_pid(), None) == platform_posix.REASON_GONE
    assert platform_compat.tree_check(os.getpid(), None) == platform_posix.REASON_OUR_GROUP
    leader = spawn(SLEEPER, **platform_compat.spawn_options())
    assert platform_compat.tree_check(leader.pid, leader.pid) == platform_posix.REASON_OUR_GROUP
    assert platform_compat.tree_check(leader.pid, None) is None
    grouped = spawn(SLEEPER, process_group=0)
    assert platform_compat.tree_check(grouped.pid, None) == platform_posix.REASON_NOT_LEADER


@posix_only
def test_tree_check_reason_texts_are_the_ones_cancel_reports() -> None:
    from agentflow import platform_posix

    assert platform_posix.REASON_GONE == "it is not running (or not ours)"
    assert platform_posix.REASON_OUR_GROUP == "it is in this process's or the runner's process group"
    assert platform_posix.REASON_NOT_LEADER == "it is not the session leader the runner starts each agent as"


@posix_only
def test_tree_check_ignores_a_runner_that_is_gone(spawn) -> None:
    leader = spawn(SLEEPER, **platform_compat.spawn_options())
    assert platform_compat.tree_check(leader.pid, _reaped_pid()) is None


@posix_only
def test_process_info(spawn) -> None:
    child = spawn(["sleep", "30"], **platform_compat.spawn_options())
    info = platform_compat.process_info(child.pid)
    assert info is not None
    started, command = info
    assert isinstance(started, float)
    assert "sleep" in command
    assert abs(started - time.time()) < 60
    assert platform_compat.process_info(_reaped_pid()) is None


@posix_only
def test_rss_mb(spawn) -> None:
    child = spawn(SLEEPER, **platform_compat.spawn_options())
    size = platform_compat.rss_mb(child.pid, child.pid, env=dict(os.environ), timeout_s=5)
    assert isinstance(size, float) and size > 0
    assert platform_compat.rss_mb(child.pid, child.pid + 1, env=dict(os.environ), timeout_s=5) is None


# --------------------------------------------------------------------------- safe opens


@posix_only
def test_open_nofollow_refuses_a_symlink(tmp_path: Path) -> None:
    (tmp_path / "real").write_text("x", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(OSError) as raised:
        platform_compat.open_nofollow(tmp_path / "link", os.O_RDONLY, nonblock=False)
    assert raised.value.errno in (errno.ELOOP, errno.EMLINK, getattr(errno, "EFTYPE", -1))


@posix_only
def test_open_nofollow_creates_with_the_given_mode(tmp_path: Path) -> None:
    old = os.umask(0)
    try:
        fd = platform_compat.open_nofollow(tmp_path / "new", os.O_WRONLY | os.O_CREAT, 0o640, nonblock=False)
    finally:
        os.umask(old)
        os.close(fd)
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o640


@posix_only
def test_open_nofollow_nonblock_opens_a_fifo(tmp_path: Path) -> None:
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    opened: list[int] = []
    worker = threading.Thread(
        target=lambda: opened.append(platform_compat.open_nofollow(fifo, os.O_RDONLY, nonblock=True)), daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive()
    os.close(opened[0])


@posix_only
def test_open_nonblock_follows_a_symlink(tmp_path: Path) -> None:
    target = tmp_path / "real"
    target.write_text("hello", encoding="utf-8")
    (tmp_path / "link").symlink_to(target)
    fd = platform_compat.open_nonblock(tmp_path / "link", os.O_RDONLY)
    try:
        assert os.fstat(fd).st_ino == target.stat().st_ino
    finally:
        os.close(fd)


@posix_only
def test_open_dir_nofollow_refuses_a_symlinked_folder(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(OSError) as raised:
        platform_compat.open_dir_nofollow(tmp_path / "link")
    assert raised.value.errno in (errno.ELOOP, errno.ENOTDIR)
    fd = platform_compat.open_dir_nofollow(tmp_path / "real")
    os.close(fd)


@pytest.fixture
def folder(tmp_path: Path):
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


@posix_only
def test_open_dir_in_refuses_a_symlinked_folder(tmp_path: Path, folder: int) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(OSError) as raised:
        platform_compat.open_dir_in(folder, "link")
    assert raised.value.errno in (errno.ELOOP, errno.ENOTDIR)
    os.close(platform_compat.open_dir_in(folder, "real"))


@posix_only
def test_open_in_refuses_a_symlink_and_opens_a_file(tmp_path: Path, folder: int) -> None:
    (tmp_path / "real").write_text("abc", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(OSError) as raised:
        platform_compat.open_in(folder, "link", os.O_RDONLY, nonblock=True)
    assert raised.value.errno in (errno.ELOOP, errno.EMLINK, getattr(errno, "EFTYPE", -1))
    fd = platform_compat.open_in(folder, "real", os.O_RDONLY, nonblock=True)
    try:
        assert os.read(fd, 10) == b"abc"
    finally:
        os.close(fd)


@posix_only
def test_stat_in_does_not_follow(tmp_path: Path, folder: int) -> None:
    (tmp_path / "real").write_text("x", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert stat.S_ISLNK(platform_compat.stat_in(folder, "link").st_mode)
    assert stat.S_ISREG(platform_compat.stat_in(folder, "real").st_mode)


@posix_only
def test_create_new_in_refuses_existing_and_dangling_symlink(tmp_path: Path, folder: int) -> None:
    (tmp_path / "exists").write_text("x", encoding="utf-8")
    (tmp_path / "dangling").symlink_to(tmp_path / "nowhere")
    for name in ("exists", "dangling"):
        with pytest.raises(FileExistsError):
            platform_compat.create_new_in(folder, name, 0o600)
    assert not (tmp_path / "nowhere").exists()
    old = os.umask(0)
    try:
        fd = platform_compat.create_new_in(folder, "fresh", 0o640)
    finally:
        os.umask(old)
        os.close(fd)
    assert stat.S_IMODE((tmp_path / "fresh").stat().st_mode) == 0o640


@posix_only
def test_unlink_in_and_replace_in(tmp_path: Path) -> None:
    box = tmp_path / "box"  # the `tmp_path` fixture folder holds other files, so use a folder of its own
    box.mkdir()
    (box / "a").write_text("payload", encoding="utf-8")
    fd = os.open(box, os.O_RDONLY | os.O_DIRECTORY)
    try:
        platform_compat.replace_in(fd, "a", "b")
        assert sorted(p.name for p in box.iterdir()) == ["b"]
        assert (box / "b").read_text(encoding="utf-8") == "payload"
        platform_compat.unlink_in(fd, "b")
        assert list(box.iterdir()) == []
    finally:
        os.close(fd)


@posix_only
def test_fsync_dir_on_a_folder(tmp_path: Path) -> None:
    assert platform_compat.fsync_dir(tmp_path) is None


# --------------------------------------------------------------------------- owner and small names


@posix_only
def test_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "secret"
    path.write_text("x", encoding="utf-8")
    path.chmod(0o600)
    assert platform_compat.owner_only(path.stat(), path) is True
    path.chmod(0o644)
    assert platform_compat.owner_only(path.stat(), path) is False


@posix_only
def test_make_owner_only(tmp_path: Path) -> None:
    folder_path, file_path = tmp_path / "dir", tmp_path / "file"
    folder_path.mkdir()
    file_path.write_text("x", encoding="utf-8")
    platform_compat.make_owner_only(folder_path, directory=True)
    platform_compat.make_owner_only(file_path, directory=False)
    assert stat.S_IMODE(folder_path.stat().st_mode) == 0o700
    assert stat.S_IMODE(file_path.stat().st_mode) == 0o600


@posix_only
def test_hangup_signals_and_shell_command() -> None:
    assert platform_compat.hangup_signals() == (signal.SIGHUP,)
    assert platform_compat.shell_command("x") == ("x", True)


@posix_only
def test_spawn_and_detach_options() -> None:
    assert platform_compat.spawn_options() == {"start_new_session": True}
    assert platform_compat.detach_options() == {"start_new_session": True}
    assert platform_compat.track(object()) is None


@posix_only
def test_backend_reads_stdlib_names_at_call_time(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: calls.append((pid, sig)))
    platform_compat.terminate_tree(12345)
    platform_compat.kill_tree(12345)
    assert calls == [(12345, signal.SIGTERM), (12345, signal.SIGKILL)]
    path = tmp_path / "secret"
    path.write_text("x", encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setattr(os, "getuid", lambda: -1)
    assert platform_compat.owner_only(path.stat(), path) is False
