"""The Windows backend's `ctypes` plumbing (issue #237, W2): the pure parts run on every platform."""

from __future__ import annotations

import errno
import subprocess
import sys
from pathlib import Path

import pytest

from agentflow import platform_windows_api as api

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_no_dll_is_loaded_at_import():
    code = (
        f"import sys; sys.path.insert(0, {str(REPO_ROOT)!r}); sys.modules['msvcrt'] = None\n"
        "from agentflow import platform_windows_api as api\n"
        "assert api._DLLS == {}, api._DLLS\n"
        "print('ok')\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ok"


@pytest.mark.parametrize(("code", "cls"), [
    (2, FileNotFoundError), (3, FileNotFoundError), (161, FileNotFoundError), (5, PermissionError),
    (32, PermissionError), (80, FileExistsError), (183, FileExistsError), (267, NotADirectoryError),
])
def test_win_error_picks_the_subclass(code, cls):
    exc = api.win_error(code, "x")
    assert type(exc) is cls
    assert exc.filename == "x"
    assert str(code) in exc.strerror


def test_errno_for_defaults_to_einval():
    assert api.errno_for(87) == api.errno_for(123) == errno.EINVAL
    assert api.errno_for(99999) == errno.EINVAL
    assert api.errno_for(206) == errno.ENAMETOOLONG
    assert api.errno_for(33) == api.errno_for(1920) == errno.EACCES


def test_win_error_without_a_filename_has_none():
    exc = api.win_error(5)
    assert type(exc) is PermissionError
    assert exc.filename is None


def test_filetime_to_epoch():
    assert api.filetime_to_epoch(116444736000000000) == 0.0
    assert api.filetime_to_epoch(116444736000000000 + 15 * 10_000_000) == 15.0


def test_the_constants_are_the_win32_values():
    assert (api.CREATE_SUSPENDED, api.DETACHED_PROCESS, api.CREATE_NEW_PROCESS_GROUP) == (0x4, 0x8, 0x200)
    assert (api.STILL_ACTIVE, api.WAIT_OBJECT_0) == (259, 0)
    assert api.FILE_FLAG_BACKUP_SEMANTICS == 0x02000000
    assert api.FILE_FLAG_OPEN_REPARSE_POINT == 0x00200000
    assert api.FILE_ATTRIBUTE_REPARSE_POINT == 0x400
    assert api.FILE_SHARE_READ | api.FILE_SHARE_WRITE | api.FILE_SHARE_DELETE == 7
    assert api.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x2000
    assert api.JobObjectExtendedLimitInformation == 9


@pytest.mark.skipif(sys.platform != "win32" or sys.maxsize <= 2**32, reason="the Win32 sizes of a 64-bit process")
def test_the_structures_have_the_win32_sizes():
    import ctypes

    assert ctypes.sizeof(api.FILETIME) == 8
    assert ctypes.sizeof(api.BY_HANDLE_FILE_INFORMATION) == 52
    assert ctypes.sizeof(api.THREADENTRY32) == 28
    assert ctypes.sizeof(api.IO_COUNTERS) == 48
    assert ctypes.sizeof(api.JOBOBJECT_BASIC_LIMIT_INFORMATION) == 64
    assert ctypes.sizeof(api.JOBOBJECT_EXTENDED_LIMIT_INFORMATION) == 144
    assert ctypes.sizeof(api.PROCESS_MEMORY_COUNTERS) == 72


def test_closing_ignores_an_empty_handle():
    with api.closing(None) as handle:
        assert handle is None
    with api.closing(0) as handle:
        assert handle == 0
