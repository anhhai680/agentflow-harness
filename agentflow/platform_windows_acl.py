"""Owner-only files of the Windows backend (issue #237, W2): `owner_only` and `make_owner_only` over NTFS ACLs.

Contract of each name: C1 of the issue #208 spec; mechanism: section 3 of the issue #237 spec (D5, D21). The decision
over a parsed ACE list is the pure rule `platform_windows_rules.owner_only_aces`; this module only reads and writes
the security descriptor through `advapi32`.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

from agentflow import platform_windows_api as api
from agentflow.platform_windows_rules import owner_only_aces

__all__ = ["owner_only", "make_owner_only"]

_ACCESS_ALLOWED = 0
_ACCESS_DENIED = 1
_ACL_HEADER = 8  # sizeof(ACL)
_ACE_FIXED = 8  # an `ACCESS_ALLOWED_ACE` up to its SID: type, flags, size (4), the mask (4)
_ACL_ACE_COUNT_OFFSET = 4  # `AceCount` is a WORD after revision, padding and `AclSize`
_ERROR_INSUFFICIENT_BUFFER = 122


def _sid_string(sid: int) -> str:
    """A binary SID, as the `S-1-...` text that `owner_only_aces` compares."""
    text = ctypes.c_void_p()
    if not api.advapi32().ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise api.last_error()
    try:
        return ctypes.wstring_at(text.value)
    finally:
        api.kernel32().LocalFree(text)


def _current_user_sid() -> str:
    """The SID of the user this process runs as, from its token (`TokenUser`)."""
    advapi32 = api.advapi32()
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(api.kernel32().GetCurrentProcess(), api.TOKEN_QUERY, ctypes.byref(token)):
        raise api.last_error()
    with api.closing(token.value):
        needed = wintypes.DWORD(0)
        ctypes.set_last_error(0)
        advapi32.GetTokenInformation(token, api.TokenUser, None, 0, ctypes.byref(needed))
        if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER or not needed.value:
            raise api.last_error()
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, api.TokenUser, buffer, needed.value, ctypes.byref(needed)):
            raise api.last_error()
        return _sid_string(ctypes.c_void_p.from_buffer(buffer).value)  # TOKEN_USER starts with its SID pointer


def _read_aces(path: Path) -> tuple[str, list[tuple[int, str, int]] | None]:
    """`(owner SID, [(ace_type, sid, mask), ...])` of `path`; the list is None for a null DACL. Raises `OSError`.

    Only allow and deny ACEs are parsed; any other type is listed with an empty SID and a zero mask, which
    `owner_only_aces` refuses by its type alone."""
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    code = api.advapi32().GetNamedSecurityInfoW(
        str(path), api.SE_FILE_OBJECT, api.OWNER_SECURITY_INFORMATION | api.DACL_SECURITY_INFORMATION,
        ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor),
    )
    if code:
        raise api.win_error(code, str(path))
    try:
        if not owner.value:
            raise OSError(f"no owner for {path}")
        owner_sid = _sid_string(owner.value)
        if not dacl.value:
            return owner_sid, None
        count = ctypes.c_ushort.from_address(dacl.value + _ACL_ACE_COUNT_OFFSET).value
        aces: list[tuple[int, str, int]] = []
        for index in range(count):
            ace = ctypes.c_void_p()
            if not api.advapi32().GetAce(dacl, index, ctypes.byref(ace)):
                raise api.last_error()
            ace_type = ctypes.c_ubyte.from_address(ace.value).value
            if ace_type in (_ACCESS_ALLOWED, _ACCESS_DENIED):
                mask = ctypes.c_uint32.from_address(ace.value + 4).value
                aces.append((ace_type, _sid_string(ace.value + _ACE_FIXED), mask))
            else:
                aces.append((ace_type, "", 0))
        return owner_sid, aces
    finally:
        api.kernel32().LocalFree(descriptor)


def owner_only(info: os.stat_result, path: Path) -> bool:
    """Whether only the current user (and SYSTEM and Administrators) can read or write `path`; `info` is unused.

    Fails closed: when the security information can't be read, for any reason, the answer is False."""
    try:
        owner, aces = _read_aces(path)
        return owner_only_aces(owner, _current_user_sid(), aces)
    except Exception:
        return False


def make_owner_only(path: Path, *, directory: bool) -> None:
    """Own `path` as the current user, with a protected DACL of one full-control ACE for that user (`OSError` on failure).

    A folder's ACE is inherited by what it will hold. The DACL is protected, so no inherited ACE survives."""
    user = _current_user_sid()
    advapi32 = api.advapi32()
    sid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(user, ctypes.byref(sid)):
        raise api.last_error(str(path))
    try:
        size = (_ACL_HEADER + _ACE_FIXED + advapi32.GetLengthSid(sid) + 3) & ~3
        acl = ctypes.create_string_buffer(size)
        flags = api.CONTAINER_INHERIT_ACE | api.OBJECT_INHERIT_ACE if directory else 0
        if not advapi32.InitializeAcl(acl, size, api.ACL_REVISION):
            raise api.last_error(str(path))
        if not advapi32.AddAccessAllowedAceEx(acl, api.ACL_REVISION, flags, api.FILE_ALL_ACCESS, sid):
            raise api.last_error(str(path))
        code = advapi32.SetNamedSecurityInfoW(
            str(path), api.SE_FILE_OBJECT,
            api.OWNER_SECURITY_INFORMATION | api.DACL_SECURITY_INFORMATION | api.PROTECTED_DACL_SECURITY_INFORMATION,
            sid, None, acl, None,
        )
        if code:
            raise api.win_error(code, str(path))
    finally:
        api.kernel32().LocalFree(sid)
