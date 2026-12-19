"""The `ctypes` plumbing of the Windows backend (issue #237, W2): DLL handles, error mapping, structures, constants.

Every function the backend families call is declared here once, with its `argtypes` and `restype`, so no caller passes a
64-bit handle as a C `int`. The DLLs load on first use, never at import, so the module imports on every platform and
its pure parts (`errno_for`, `win_error`, `filetime_to_epoch`, the constants) are tested everywhere. `ctypes.WinDLL`
and `ctypes.get_last_error` are looked up inside functions for the same reason.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
from collections.abc import Iterator
from ctypes import wintypes

# --------------------------------------------------------------------------- constants

CREATE_SUSPENDED = 0x4
DETACHED_PROCESS = 0x8
CREATE_NEW_PROCESS_GROUP = 0x200
STILL_ACTIVE = 259

PROCESS_TERMINATE = 0x1
PROCESS_SET_QUOTA = 0x100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x100000
THREAD_SUSPEND_RESUME = 0x2

JOB_OBJECT_ASSIGN_PROCESS = 0x1
JOB_OBJECT_QUERY = 0x4
JOB_OBJECT_TERMINATE = 0x8
JOB_OBJECT_SET_ATTRIBUTES = 0x10
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9
TH32CS_SNAPTHREAD = 0x4

TOKEN_QUERY = 0x8
TokenUser = 1
SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x1
DACL_SECURITY_INFORMATION = 0x4
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
ACL_REVISION = 2
FILE_ALL_ACCESS = 0x1F01FF
CONTAINER_INHERIT_ACE = 0x2
OBJECT_INHERIT_ACE = 0x1

ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
ERROR_ALREADY_EXISTS = 183

FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_READ_ATTRIBUTES = 0x80
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
FILE_SHARE_DELETE = 4
FILE_TYPE_DISK = 1
WAIT_OBJECT_0 = 0

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value  # what `CreateFileW` returns on failure, as the unsigned handle

# --------------------------------------------------------------------------- errors

_ERRNO_FOR: dict[int, int] = {
    2: errno.ENOENT, 3: errno.ENOENT, 161: errno.ENOENT,
    5: errno.EACCES, 32: errno.EACCES, 33: errno.EACCES, 1920: errno.EACCES,
    80: errno.EEXIST, 183: errno.EEXIST,
    87: errno.EINVAL, 123: errno.EINVAL,
    206: errno.ENAMETOOLONG,
    267: errno.ENOTDIR,
}


def errno_for(winerror: int) -> int:
    """The C `errno` a Windows error code stands for; anything unlisted is `EINVAL`, as in CPython."""
    return _ERRNO_FOR.get(winerror, errno.EINVAL)


def win_error(winerror: int, filename: str | None = None) -> OSError:
    """An `OSError` for a Windows error code; the subclass (`FileNotFoundError`, ...) follows the errno."""
    return OSError(errno_for(winerror), f"Windows error {winerror}", filename)


def last_error(filename: str | None = None) -> OSError:
    """`win_error` for the last error of the calling thread (the DLLs load with `use_last_error=True`)."""
    return win_error(ctypes.get_last_error(), filename)


def filetime_to_epoch(value: int) -> float:
    """A `FILETIME` (100 ns ticks since 1601) as epoch seconds."""
    return (value - 116444736000000000) / 10_000_000


# --------------------------------------------------------------------------- structures


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", FILETIME), ("ftLastAccessTime", FILETIME),
        ("ftLastWriteTime", FILETIME), ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD), ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    ]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong), ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong), ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong), ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


# --------------------------------------------------------------------------- the DLLs

_DLLS: dict[str, object] = {}  # name -> the loaded, declared `ctypes.WinDLL`; empty until the first call

_HANDLE, _DWORD, _BOOL = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
_LPCWSTR, _LPWSTR, _VOID_P = wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p

# function name -> (restype, argtypes). Tasks that add a family add the functions they call here.
_KERNEL32: dict[str, tuple[object, list[object]]] = {
    "CloseHandle": (_BOOL, [_HANDLE]),
    "CreateFileW": (_HANDLE, [_LPCWSTR, _DWORD, _DWORD, _VOID_P, _DWORD, _DWORD, _HANDLE]),
    "GetFileType": (_DWORD, [_HANDLE]),
    "GetFileInformationByHandle": (_BOOL, [_HANDLE, ctypes.POINTER(BY_HANDLE_FILE_INFORMATION)]),
    "GetFinalPathNameByHandleW": (_DWORD, [_HANDLE, _LPWSTR, _DWORD, _DWORD]),
    # processes and Job Objects (platform_windows_jobs, platform_windows_procs)
    "GetCurrentProcess": (_HANDLE, []),
    "OpenProcess": (_HANDLE, [_DWORD, _BOOL, _DWORD]),
    "GetExitCodeProcess": (_BOOL, [_HANDLE, ctypes.POINTER(_DWORD)]),
    "GetProcessTimes": (_BOOL, [_HANDLE] + [ctypes.POINTER(FILETIME)] * 4),
    "TerminateProcess": (_BOOL, [_HANDLE, ctypes.c_uint]),
    "WaitForSingleObject": (_DWORD, [_HANDLE, _DWORD]),
    "CreateJobObjectW": (_HANDLE, [_VOID_P, _LPCWSTR]),
    "OpenJobObjectW": (_HANDLE, [_DWORD, _BOOL, _LPCWSTR]),
    "SetInformationJobObject": (_BOOL, [_HANDLE, ctypes.c_int, _VOID_P, _DWORD]),
    "AssignProcessToJobObject": (_BOOL, [_HANDLE, _HANDLE]),
    "TerminateJobObject": (_BOOL, [_HANDLE, ctypes.c_uint]),
    "IsProcessInJob": (_BOOL, [_HANDLE, _HANDLE, ctypes.POINTER(_BOOL)]),
    "CreateToolhelp32Snapshot": (_HANDLE, [_DWORD, _DWORD]),
    "Thread32First": (_BOOL, [_HANDLE, ctypes.POINTER(THREADENTRY32)]),
    "Thread32Next": (_BOOL, [_HANDLE, ctypes.POINTER(THREADENTRY32)]),
    "OpenThread": (_HANDLE, [_DWORD, _BOOL, _DWORD]),
    "ResumeThread": (_DWORD, [_HANDLE]),
    "LocalFree": (_VOID_P, [_VOID_P]),
}
_ADVAPI32: dict[str, tuple[object, list[object]]] = {
    # the owner-only ACL check (platform_windows_acl); the `*SecurityInfoW` calls return the error code itself
    "OpenProcessToken": (_BOOL, [_HANDLE, _DWORD, ctypes.POINTER(_HANDLE)]),
    "GetTokenInformation": (_BOOL, [_HANDLE, ctypes.c_int, _VOID_P, _DWORD, ctypes.POINTER(_DWORD)]),
    "ConvertSidToStringSidW": (_BOOL, [_VOID_P, ctypes.POINTER(_VOID_P)]),
    "ConvertStringSidToSidW": (_BOOL, [_LPCWSTR, ctypes.POINTER(_VOID_P)]),
    "GetLengthSid":(_DWORD, [_VOID_P]),
    "GetNamedSecurityInfoW": (_DWORD, [
        _LPCWSTR, ctypes.c_int, _DWORD, ctypes.POINTER(_VOID_P), ctypes.POINTER(_VOID_P),
        ctypes.POINTER(_VOID_P), ctypes.POINTER(_VOID_P), ctypes.POINTER(_VOID_P),
    ]),
    "SetNamedSecurityInfoW": (_DWORD, [_LPWSTR, ctypes.c_int, _DWORD, _VOID_P, _VOID_P, _VOID_P, _VOID_P]),
    "GetAce": (_BOOL, [_VOID_P, _DWORD, ctypes.POINTER(_VOID_P)]),
    "InitializeAcl": (_BOOL, [_VOID_P, _DWORD, _DWORD]),
    "AddAccessAllowedAceEx": (_BOOL, [_VOID_P, _DWORD, _DWORD, _DWORD, _VOID_P]),
}
_PSAPI: dict[str, tuple[object, list[object]]] = {
    "GetProcessMemoryInfo": (_BOOL, [_HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), _DWORD]),
}


def _load(name: str, declarations: dict[str, tuple[object, list[object]]]) -> ctypes.WinDLL:
    dll = _DLLS.get(name)
    if dll is None:
        dll = ctypes.WinDLL(name, use_last_error=True)
        for function, (restype, argtypes) in declarations.items():
            declared = getattr(dll, function)
            declared.restype = restype
            declared.argtypes = argtypes
        _DLLS[name] = dll
    return dll


def kernel32() -> ctypes.WinDLL:
    return _load("kernel32", _KERNEL32)


def advapi32() -> ctypes.WinDLL:
    return _load("advapi32", _ADVAPI32)


def psapi() -> ctypes.WinDLL:
    return _load("psapi", _PSAPI)


@contextlib.contextmanager
def closing(handle: int | None) -> Iterator[int | None]:
    """Yield `handle`, then `CloseHandle` it on exit; a `None` or 0 handle is left alone."""
    try:
        yield handle
    finally:
        if handle:
            kernel32().CloseHandle(handle)
