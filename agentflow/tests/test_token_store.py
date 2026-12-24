"""The token code every host shares: the keychain commands, the token file, and errors that chain nothing.

The keychain tests replace the process. The file tests read and write real files, on every platform."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

from agentflow import platform_compat, token_store
from agentflow.token_store import KeychainItem

SENTINEL = "SENTINELtok0123456789"
AZURE = KeychainItem("svc-a", "contoso", (("org", "contoso"),), "label a", lookup_before_clear=True)
GHE = KeychainItem("svc-g", "git.contoso.com/fabrikam", (("host", "git.contoso.com"), ("org", "fabrikam")), "label g")
ITEMS = [pytest.param(AZURE, id="azure"), pytest.param(GHE, id="ghe")]
PLATFORMS = ["darwin", "linux"]
BUS = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")


class Boom(Exception):
    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def fail(kind):
    assert sys.exc_info()[1] is None  # never called inside an `except`
    return Boom(kind)


def refused(action, *args) -> Boom:
    """Runs `action(*args, fail)`; checks that nothing is chained and nothing leaks."""
    with pytest.raises(Boom) as err:
        action(*args, fail)
    assert err.value.__cause__ is None and err.value.__context__ is None
    assert SENTINEL not in repr(err.value)
    return err.value


def attributes(item: KeychainItem) -> list[str]:
    return [part for pair in item.attributes for part in pair]


def operation(name: str, item: KeychainItem, fail) -> object:
    if name == "read":
        return token_store.read_keychain(item, fail)
    if name == "save":
        return token_store.save_keychain(item, SENTINEL, fail)
    return token_store.clear_keychain(item, fail)


@pytest.fixture
def tool(monkeypatch, tmp_path):
    """`(platform, *replies) -> calls`: each reply is `(returncode, stdout)` or an exception to raise."""

    def install(platform: str, *replies) -> list[tuple[list[str], dict]]:
        calls: list[tuple[list[str], dict]] = []
        queue = list(replies)

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            reply = queue.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return subprocess.CompletedProcess(argv, reply[0], reply[1], b"")

        monkeypatch.setattr(token_store, "platform_name", lambda: platform)
        monkeypatch.setattr(token_store.shutil, "which", lambda name: str(tmp_path / name))
        monkeypatch.setattr(token_store.subprocess, "run", run)
        return calls

    return install


def exe(tmp_path, platform: str) -> str:
    return str(tmp_path / ("security" if platform == "darwin" else "secret-tool"))


@pytest.mark.parametrize(
    ("platform", "name"),
    [("darwin", "security"), ("linux", "secret-tool"), ("linux2", "secret-tool"), ("win32", None), ("freebsd14", None)],
)
def test_keychain_tool(monkeypatch, platform, name):
    assert token_store.keychain_tool(platform) == name
    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    assert token_store.keychain_tool() == name


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("item", ITEMS)
def test_read_argv(tool, tmp_path, platform, item):
    calls = tool(platform, (0, b"tok\n"))
    assert token_store.read_keychain(item, fail) == "tok"
    ((argv, kwargs),) = calls
    path = exe(tmp_path, platform)
    if platform == "darwin":
        assert argv == [path, "find-generic-password", "-s", item.service, "-a", item.account, "-w"]
    else:
        assert argv == [path, "lookup", "service", item.service, *attributes(item)]
    assert kwargs["stdin"] is subprocess.DEVNULL and "input" not in kwargs
    assert kwargs["timeout"] == 10 and kwargs["capture_output"] is True


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("item", ITEMS)
def test_save_argv_and_stdin(tool, tmp_path, platform, item):
    calls = tool(platform, (0, b""))
    token_store.save_keychain(item, SENTINEL, fail)
    ((argv, kwargs),) = calls
    path = exe(tmp_path, platform)
    if platform == "darwin":
        assert argv == [path, "-i"]
        line = f"add-generic-password -U -s {item.service} -a {item.account} -w {SENTINEL}\n"
        assert kwargs["input"] == line.encode("ascii")
    else:
        assert argv == [path, "store", "--label", item.label, "service", item.service, *attributes(item)]
        assert kwargs["input"] == SENTINEL.encode("ascii")
    assert not [part for part in argv if SENTINEL in part]
    assert "stdin" not in kwargs


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("item", ITEMS)
def test_clear_argv(tool, tmp_path, platform, item):
    calls = tool(platform, (0, b"tok"), (0, b""))
    assert token_store.clear_keychain(item, fail) is True
    path = exe(tmp_path, platform)
    if platform == "darwin":
        expected = [[path, "delete-generic-password", "-s", item.service, "-a", item.account]]
    else:
        expected = [[path, "clear", "service", item.service, *attributes(item)]]
        if item.lookup_before_clear:
            expected.insert(0, [path, "lookup", "service", item.service, *attributes(item)])
    assert [argv for argv, _ in calls] == expected


@pytest.mark.parametrize("item", ITEMS)
def test_clear_says_false_only_when_it_knows(tool, item):
    calls = tool("darwin", (44, b""))
    assert token_store.clear_keychain(item, fail) is False
    assert len(calls) == 1
    calls = tool("linux", (1, b""))
    if item.lookup_before_clear:
        assert token_store.clear_keychain(item, fail) is False
        assert [argv[1] for argv, _ in calls] == ["lookup"]
    else:
        assert refused(token_store.clear_keychain, item).kind == "tool_failed"
        assert [argv[1] for argv, _ in calls] == ["clear"]


def test_clear_drops_what_it_looked_up(tool):
    calls = tool("linux", (0, b"\xff"), (0, b""))
    assert token_store.clear_keychain(AZURE, fail) is True
    assert [argv[1] for argv, _ in calls] == ["lookup", "clear"]


@pytest.mark.parametrize(("platform", "reply"), [("darwin", (44, b"")), ("linux", (1, b""))])
def test_missing(tool, platform, reply):
    tool(platform, reply)
    assert refused(token_store.read_keychain, AZURE).kind == "missing"


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("stdout", [b"", b"\n"])
def test_empty_is_not_missing(tool, platform, stdout):
    tool(platform, (0, stdout))
    assert token_store.read_keychain(AZURE, fail) == ""
    tool("linux", (1, b"x"))
    assert refused(token_store.read_keychain, AZURE).kind == "tool_failed"


@pytest.mark.parametrize(("stdout", "text"), [(b"tok\n", "tok"), (b"tok\n\n", "tok\n"), (b"tok\r\n", "tok\r")])
def test_one_newline_is_dropped(tool, stdout, text):
    tool("linux", (0, stdout))
    assert token_store.read_keychain(AZURE, fail) == text


@pytest.mark.parametrize(("platform", "extra"), [("darwin", ()), ("linux", BUS)])
def test_the_environment_is_minimal(tool, monkeypatch, platform, extra):
    for name in ("PATH", "HOME", *BUS, "GH_TOKEN"):
        monkeypatch.setenv(name, f"value of {name}")
    calls = tool(platform, (0, b"tok"))
    token_store.read_keychain(AZURE, fail)
    assert calls[0][1]["env"] == {name: f"value of {name}" for name in ("PATH", "HOME", *extra)}


@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_environment_leaves_out_what_is_not_set(tool, monkeypatch, platform):
    for name in ("PATH", "HOME", *BUS):
        monkeypatch.delenv(name, raising=False)
    calls = tool(platform, (0, b"tok"))
    token_store.read_keychain(AZURE, fail)
    assert calls[0][1]["env"] == {"PATH": ""}


@pytest.mark.parametrize("action", ["read", "save", "clear"])
def test_no_tool(tool, monkeypatch, action):
    for platform, which in (
        ("win32", lambda name: f"/bin/{name}"),
        ("darwin", lambda name: None),
        ("linux", lambda name: None),
        ("darwin", lambda name: os.path.join(".", name)),
        ("linux", lambda name: os.path.join(".", name)),
    ):
        calls = tool(platform)
        monkeypatch.setattr(token_store.shutil, "which", which)
        for item in (AZURE, GHE):
            assert refused(operation, action, item).kind == "no_tool"
        assert calls == []


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("item", ITEMS)
@pytest.mark.parametrize("action", ["read", "save", "clear"])
@pytest.mark.parametrize(
    "reply",
    [
        pytest.param((1, SENTINEL.encode()), id="exit-1"),
        pytest.param(OSError("x"), id="os-error"),
        pytest.param(subprocess.TimeoutExpired(["x"], 10, output=SENTINEL.encode()), id="timeout"),
    ],
)
def test_a_failing_tool(tool, platform, item, action, reply):
    calls = tool(platform, reply)
    assert refused(operation, action, item).kind == "tool_failed"
    assert len(calls) == 1


@pytest.mark.parametrize("platform", PLATFORMS)
def test_bytes_that_are_not_ascii(tool, platform):
    tool(platform, (0, SENTINEL.encode() + b"\xff"))
    assert refused(token_store.read_keychain, AZURE).kind == "malformed"


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
@pytest.mark.parametrize("value", ["a b", 'a"b', "a'b", "a\nb", "é", ""])
@pytest.mark.parametrize("place", ["service", "account", "secret"])
def test_save_refuses_unsafe_input(tool, platform, value, place):
    calls = tool(platform)
    given = {"service": "svc", "account": "contoso", "secret": SENTINEL, place: value}
    item = KeychainItem(given["service"], given["account"], (("org", "contoso"),), "label")
    assert refused(token_store.save_keychain, item, given["secret"]).kind == "malformed"
    assert calls == []


@pytest.mark.parametrize("platform", PLATFORMS)
def test_save_accepts_what_the_hosts_accept(tool, platform):
    calls = tool(platform, (0, b""))
    item = KeychainItem("svc-g", "git.contoso.com/fab-rikam", (("org", "fab-rikam"),), "a label with spaces")
    token_store.save_keychain(item, "-a_B9", fail)
    assert b"-a_B9" in calls[0][1]["input"]


# Real files. No skip of any kind: these run on native Windows too.


@pytest.fixture
def path(tmp_path) -> Path:
    return tmp_path / "secrets" / "x.token"


def test_write_read_replace_remove(path):
    token_store.write_file(path, SENTINEL, fail)
    assert token_store.read_file(path, fail) == SENTINEL
    assert platform_compat.owner_only(os.lstat(path), path) is True
    if os.name == "posix":
        assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
        assert stat.S_IMODE(os.lstat(path.parent).st_mode) == 0o700
    token_store.write_file(path, "second", fail)
    assert token_store.read_file(path, fail) == "second"
    assert token_store.remove_file(path, fail) is True
    assert token_store.remove_file(path, fail) is False
    assert refused(token_store.read_file, path).kind == "missing"


@pytest.mark.parametrize("platform", [None, "win32"])
def test_a_new_file_holds_one_lf_on_windows_too(monkeypatch, path, platform):
    if platform:
        monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    for _ in range(2):
        token_store.write_file(path, "tok", fail)
        assert path.read_bytes() == b"tok\n"
        assert platform_compat.owner_only(os.lstat(path), path) is True


def test_a_file_others_can_read_is_refused(path):
    token_store.write_file(path, SENTINEL, fail)
    if sys.platform == "win32":
        subprocess.run(["icacls", str(path), "/grant", "*S-1-5-32-545:R"], capture_output=True, check=True)
    else:
        os.chmod(path, 0o644)
    assert refused(token_store.read_file, path).kind == "refused_file"


def test_what_is_not_a_small_regular_file_is_refused(tmp_path, path):
    folder = tmp_path / "folder"
    folder.mkdir()
    assert refused(token_store.read_file, folder).kind == "refused_file"
    token_store.write_file(path, SENTINEL, fail)
    link = path.parent / "link.token"
    link.symlink_to(path)
    assert refused(token_store.read_file, link).kind == "refused_file"
    path.write_bytes(b"a" * 4096)
    assert token_store.read_file(path, fail) == "a" * 4096
    path.write_bytes(b"a" * 4097)
    assert refused(token_store.read_file, path).kind == "refused_file"


def test_a_file_that_is_not_ascii(path):
    token_store.write_file(path, SENTINEL, fail)
    path.write_bytes(SENTINEL.encode() + b"\xff")
    assert refused(token_store.read_file, path).kind == "malformed"


def test_a_file_swapped_during_the_read_is_refused(monkeypatch, path):
    token_store.write_file(path, SENTINEL, fail)
    real = os.lstat
    seen: list[int] = []

    def lstat(target, *args, **kwargs):
        info = real(target, *args, **kwargs)
        if Path(target) != path:
            return info
        seen.append(1)
        if len(seen) == 1:
            return info
        return types.SimpleNamespace(
            st_ino=info.st_ino + 1, st_dev=info.st_dev, st_mode=info.st_mode, st_uid=info.st_uid, st_size=info.st_size)

    monkeypatch.setattr(token_store.os, "lstat", lstat)
    assert refused(token_store.read_file, path).kind == "refused_file"
    assert len(seen) >= 2


@pytest.mark.parametrize("parent", ["a file", "a symlink to a folder"])
def test_write_refuses_a_folder_it_cannot_use(tmp_path, path, parent):
    real = tmp_path / "real"
    if parent == "a file":
        path.parent.write_bytes(b"kept")
    else:
        real.mkdir()
        path.parent.symlink_to(real, target_is_directory=True)
    assert refused(token_store.write_file, path, SENTINEL).kind == "refused_file"
    if parent == "a file":
        assert path.parent.read_bytes() == b"kept"
    else:
        assert list(real.iterdir()) == []


def test_remove_never_follows_a_link(tmp_path, path):
    target = tmp_path / "target"
    target.write_bytes(b"kept")
    path.parent.mkdir()
    path.symlink_to(target)
    assert token_store.remove_file(path, fail) is True
    assert not os.path.lexists(path)
    assert target.read_bytes() == b"kept"


def test_a_failed_remove(monkeypatch, path):
    token_store.write_file(path, SENTINEL, fail)

    def remove(target):
        raise PermissionError(f"cannot remove {target}")

    monkeypatch.setattr(token_store.safeio, "remove", remove)
    assert refused(token_store.remove_file, path).kind == "tool_failed"
    assert path.exists()
