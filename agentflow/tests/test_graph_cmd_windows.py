"""Issue #247: the pinned graph command on Windows. The run pins the forward-slash drive form
(`C:/Users/me/.local/bin/agentflow.exe`), so the command check must accept it on every OS."""
import os
import stat
import sys
from pathlib import Path

import pytest

from agentflow import graph_pin, winpaths
from agentflow.agents import graph_allow, graph_cmd_ok

WINDOWS_CMD = "C:/Users/me/.local/bin/agentflow.exe"


def test_graph_cmd_ok_takes_the_forward_slash_windows_drive_path():
    assert graph_cmd_ok(WINDOWS_CMD) is True
    rules = graph_allow(WINDOWS_CMD)
    assert rules  # not [] : the read-only role may run the `graph` read subcommands
    assert rules[:3] == [f"Bash({WINDOWS_CMD} graph status)", f"Bash({WINDOWS_CMD} graph status *)",
                         f"Bash({WINDOWS_CMD} graph query *)"]
    assert len(rules) == len(graph_allow("/usr/bin/agentflow"))  # the same rules as for a POSIX path


@pytest.mark.parametrize("cmd", [
    "C:\\Users\\me\\agentflow.exe",       # a backslash is a permission-rule character
    "C:/Users/me/../agentflow.exe",       # not its own normpath
    "C://Users/me/agentflow.exe",         # doubled separator
    "C:/Users/me/agentflow.exe ",         # a space
    "C:/Users/My Docs/agentflow.exe",     # a space in a folder
    "C:Users/me/agentflow.exe",           # drive-relative
    "CC:/Users/me/agentflow.exe",         # not a drive letter
    "1:/Users/me/agentflow.exe",
    "C:/",                                # nothing after the root
])
def test_graph_cmd_ok_refuses_the_other_windows_forms(cmd):
    assert graph_cmd_ok(cmd) is False
    assert graph_allow(cmd) == []


def test_graph_cmd_ok_keeps_the_posix_rules():
    assert graph_cmd_ok("/usr/local/bin/agentflow") is True
    assert graph_cmd_ok("agentflow") is False
    assert graph_cmd_ok("/usr/local/../bin/agentflow") is False


def test_forward_slashes_changes_a_windows_path_only_on_windows():
    assert winpaths.forward_slashes("C:\\Users\\me\\agentflow.exe", windows=True) == "C:/Users/me/agentflow.exe"
    assert winpaths.forward_slashes("a\\b", windows=False) == "a\\b"


def test_replace_retries_a_permission_error_on_windows(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("new")
    dst.write_text("old")
    real, calls, pauses = os.replace, [], []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    winpaths.replace(src, dst, windows=True, sleep=pauses.append)
    assert dst.read_text() == "new" and len(calls) == 3
    assert pauses == [0.05, 0.1]


def test_replace_gives_up_with_the_error_and_leaves_the_target(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("new")
    dst.write_text("old")
    calls = []

    def locked(a, b):
        calls.append(1)
        raise PermissionError("in use")

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(PermissionError):
        winpaths.replace(src, dst, windows=True, sleep=lambda s: None)
    assert len(calls) == winpaths.REPLACE_TRIES
    assert dst.read_text() == "old"


def test_replace_does_not_retry_off_windows(tmp_path, monkeypatch):
    calls = []

    def locked(a, b):
        calls.append(1)
        raise PermissionError("denied")

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(PermissionError):
        winpaths.replace(tmp_path / "a", tmp_path / "b", windows=False, sleep=lambda s: pytest.fail("slept"))
    assert calls == [1]


def _plain_file(path: Path) -> str:
    path.write_text("x")
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)  # no exec bit, as on Windows for a name with no executable extension
    return str(path)


def test_entry_command_finds_agentflow_exe_without_an_exec_bit(tmp_path, monkeypatch):
    exe = _plain_file(tmp_path / "agentflow.exe")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    found = graph_pin.entry_command("flow.py", tmp_path / "engine", windows=True)
    assert found == exe.replace("\\", "/")


def test_entry_command_wants_the_exec_bit_off_windows(tmp_path, monkeypatch):
    _plain_file(tmp_path / "agentflow")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    assert graph_pin.entry_command("flow.py", tmp_path / "engine", windows=False) is None


def test_graph_path_takes_a_backslash_path_on_windows_only(monkeypatch):
    import argparse

    from agentflow import graph_cli

    monkeypatch.setattr(winpaths, "is_windows", lambda: True)
    assert graph_cli._graph_path("agentflow\\graph_cli.py") == "agentflow/graph_cli.py"
    for bad in ("C:\\x\\y.py", "C:/x/y.py", "\\\\server\\share", "..\\x.py", "a\\..\\..\\x.py"):
        with pytest.raises(argparse.ArgumentTypeError):
            graph_cli._graph_path(bad)
    monkeypatch.setattr(winpaths, "is_windows", lambda: False)
    with pytest.raises(argparse.ArgumentTypeError):
        graph_cli._graph_path("agentflow\\graph_cli.py")


def test_publish_waits_out_a_reader_holding_the_index_on_windows(tmp_path, monkeypatch):
    import sqlite3

    from agentflow import graph_store

    path, temp = tmp_path / "graph.sqlite", tmp_path / "graph.sqlite.tmp"
    path.write_text("old")
    conn = sqlite3.connect(temp)
    conn.execute("CREATE TABLE t (x)")
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(1)
        if len(calls) == 1:
            raise PermissionError("in use")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(winpaths, "is_windows", lambda: True)
    monkeypatch.setattr(winpaths.time, "sleep", lambda s: None)
    graph_store.publish(conn, temp, path)
    assert len(calls) == 2 and not temp.exists()
    assert sqlite3.connect(path).execute("SELECT name FROM sqlite_master").fetchall() == [("t",)]
