"""The Windows backend's pure rules (issue #237, C5): they import and run on every platform."""

from __future__ import annotations

import os

import pytest

from agentflow import platform_compat
from agentflow.platform_windows_rules import (
    CREATE_ALWAYS,
    CREATE_NEW,
    DEGRADED,
    GENERIC_READ,
    GENERIC_WRITE,
    OPEN_ALWAYS,
    OPEN_EXISTING,
    READ_WRITE_BITS,
    TRUNCATE_EXISTING,
    open_disposition,
    owner_only_aces,
    refused_device,
    sh_candidates,
)


def test_degraded_is_the_spec_list_and_each_is_a_c1_name():
    assert DEGRADED == ("create_new_in", "unlink_in", "open_in", "open_dir_in", "stat_in", "replace_in",
                        "fsync_dir", "tree_check", "process_info", "hangup_signals")
    assert set(DEGRADED) <= set(platform_compat.__all__)


@pytest.mark.parametrize("path", [
    r"\\.\pipe\x", "//./pipe/x", r"C:\x\NUL", "C:/x/Nul", r"C:\a\con.txt", r"C:\a\COM1\b", r"C:\a\aux .md",
    r"C:\a\LPT¹", r"C:\a\CONIN$", r"\\?\GLOBALROOT\Device\x", r"\\srv\pipe\x", r"\\srv\MailSlot\x",
    r"C:\a\COM0", r"C:\a\conout$.log", r"C:\a\COM³.x", r"C:\a\prn"])
def test_refused_device(path):
    assert refused_device(path) is True


@pytest.mark.parametrize("path", [
    r"C:\a\console.txt", r"C:\a\COM10", r"\\?\C:\a\b", r"\\?\UNC\srv\share\x", r"\\srv\share\x", r"C:\a\nulls\b",
    r"C:\a\com.d\b", r"C:\a\LPT"])
def test_refused_device_accepts(path):
    assert refused_device(path) is False


USER, ADMINS, SYSTEM = "S-1-5-21-1-2-3-1001", "S-1-5-32-544", "S-1-5-18"


def test_read_write_bits_are_the_spec_mask():
    assert READ_WRITE_BITS == 0x1 | 0x2 | 0x4 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000 | 0x80000000


def test_owner_only_aces():
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF)]) is True
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, SYSTEM, 0x1F01FF), (0, ADMINS, 0x1F01FF)]) is True
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-5-21-9-9-9-1002", 0x1)]) is False
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-1-0", 0x80000000)]) is False  # Everyone
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-5-32-545", 0x2)]) is False  # Users write
    assert owner_only_aces(ADMINS, USER, [(0, USER, 0x1F01FF)]) is False  # the owner is not the user
    assert owner_only_aces(USER, USER, None) is False  # null DACL
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (5, USER, 0x1)]) is False  # object ACE
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (1, "S-1-1-0", 0x1)]) is True  # deny narrows
    assert owner_only_aces(USER, USER, [(0, USER, 0x1F01FF), (0, "S-1-1-0", 0x20)]) is True  # execute only


def test_sh_candidates():
    assert sh_candidates(r"C:\Program Files\Git\cmd\git.exe") == [
        r"C:\Program Files\Git\usr\bin\sh.exe", r"C:\Program Files\Git\bin\sh.exe"]
    assert sh_candidates(r"C:\Program Files\Git\BIN\git.exe")[0] == r"C:\Program Files\Git\usr\bin\sh.exe"
    assert sh_candidates(r"C:\tools\git.exe") == []


def test_open_disposition():  # the values of os.O_* are read at call time
    r, w = GENERIC_READ, GENERIC_WRITE
    assert open_disposition(os.O_RDONLY) == (r, OPEN_EXISTING)
    assert open_disposition(os.O_WRONLY | os.O_CREAT | os.O_EXCL) == (w, CREATE_NEW)
    assert open_disposition(os.O_RDWR | os.O_CREAT | os.O_TRUNC) == (r | w, CREATE_ALWAYS)
    assert open_disposition(os.O_RDWR | os.O_CREAT) == (r | w, OPEN_ALWAYS)
    assert open_disposition(os.O_WRONLY | os.O_TRUNC) == (w, TRUNCATE_EXISTING)
    assert open_disposition(os.O_WRONLY | os.O_APPEND) == (w, OPEN_EXISTING)


def test_disposition_constants_are_the_win32_values():
    assert (GENERIC_READ, GENERIC_WRITE) == (0x80000000, 0x40000000)
    assert (CREATE_NEW, CREATE_ALWAYS, OPEN_EXISTING, OPEN_ALWAYS, TRUNCATE_EXISTING) == (1, 2, 3, 4, 5)
