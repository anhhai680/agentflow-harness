"""Where a host's token is kept on this machine: the platform's keychain tool, or an owner-only file (issue-278).

An actor module: it reads files and runs the keychain tool. It imports the stdlib, `platform_compat` and `safeio`, and
no other engine module, so it knows no host: each caller hands it the names (`KeychainItem`) or the path, and `fail`,
which turns a kind into the host's own error. The kinds are a closed set: `no_tool`, `tool_failed`, `missing`,
`malformed` and `refused_file`.

A token reaches a tool only by its stdin, never argv (where `ps` shows it). `fail` is called, and its error raised,
outside any `except`: the fault there can hold the tool's output or the bytes that did not decode, and so a token, and
a raise inside the block would chain it to the error.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from agentflow import platform_compat, safeio

TOOL_TIMEOUT_S = 10
FILE_MAX_BYTES = 4096
_MAC_MISSING = 44  # `security`'s exit status for an item that is not there
_BUS = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")  # what `secret-tool` needs to reach the session's keyring
_SAFE = re.compile(r"[A-Za-z0-9._/-]+")  # nothing that can break out of a line of `security -i`

Fail = Callable[[str], Exception]  # a kind -> the host's own error; it returns the error, and this module raises it


@dataclass(frozen=True)
class KeychainItem:
    """Where one host keeps one token. It holds names only, never a token."""

    service: str
    account: str  # macOS: `-a`
    attributes: tuple[tuple[str, str], ...]  # Linux: the pairs after `service <service>`, in order
    label: str  # Linux: `--label`
    lookup_before_clear: bool = False  # Linux: `clear_keychain` looks the item up before it clears it


def platform_name() -> str:
    return sys.platform


def keychain_tool(platform: str | None = None) -> str | None:
    """The keychain tool of `platform` (a `sys.platform` value; None asks about this machine), or None where there is no
    keychain: native Windows. It does not check that the tool is installed."""
    if platform is None:
        platform = platform_name()
    if platform == "darwin":
        return "security"
    return "secret-tool" if platform.startswith("linux") else None


def _find(name: str, fail: Fail) -> str:
    """The tool on `PATH` as an absolute path: a relative entry (a `.`, an empty one) never finds one."""
    found = shutil.which(name)
    if not found or not os.path.isabs(found):
        raise fail("no_tool")
    return found


def _run(args: Sequence[str], fail: Fail, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """The platform's keychain tool with `args`: bounded, a minimal environment, stdin closed unless given."""
    name = keychain_tool()
    if name is None:
        raise fail("no_tool")
    exe = _find(name, fail)
    env = {"PATH": os.environ.get("PATH", "")}
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    if name == "secret-tool":
        env.update({key: os.environ[key] for key in _BUS if key in os.environ})
    done = None
    try:
        feed = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        done = subprocess.run([exe, *args], capture_output=True, timeout=TOOL_TIMEOUT_S, env=env, **feed)
    except (subprocess.SubprocessError, OSError):
        pass  # raised below: the exception can hold the tool's output, and so a token
    if done is None:
        raise fail("tool_failed")
    return done


def _attributes(item: KeychainItem) -> list[str]:
    return [part for pair in item.attributes for part in pair]


def _lookup(item: KeychainItem, fail: Fail) -> bytes | None:
    """The stored value's bytes, or None when the keychain has no such item."""
    if keychain_tool() == "security":
        done = _run(["find-generic-password", "-s", item.service, "-a", item.account, "-w"], fail)
        if done.returncode == _MAC_MISSING:
            return None
    else:
        done = _run(["lookup", "service", item.service, *_attributes(item)], fail)
        if done.returncode == 1 and not done.stdout:
            return None
    if done.returncode != 0:
        raise fail("tool_failed")
    return done.stdout


def _text(data: bytes, fail: Fail) -> str:
    """`data` as ASCII with at most one trailing newline dropped: a CR, a blank line or a second line stays, for the
    caller's check of the token's shape."""
    text = None
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        pass  # raised below: the exception holds the bytes, and so a token
    if text is None:
        raise fail("malformed")
    return text[:-1] if text.endswith("\n") else text


def read_keychain(item: KeychainItem, fail: Fail) -> str:
    """The item's value, which can be empty; the caller checks the token's shape."""
    raw = _lookup(item, fail)
    if raw is None:
        raise fail("missing")
    return _text(raw, fail)


def save_keychain(item: KeychainItem, secret: str, fail: Fail) -> None:
    """Store `secret` in the item. The service, the account and the secret are checked first, on every platform, so
    nothing in them can break out of a tool's input."""
    if any(_SAFE.fullmatch(value) is None for value in (item.service, item.account, secret)):
        raise fail("malformed")
    if keychain_tool() == "security":
        line = f"add-generic-password -U -s {item.service} -a {item.account} -w {secret}\n"
        done = _run(["-i"], fail, line.encode("ascii"))
    else:
        args = ["store", "--label", item.label, "service", item.service, *_attributes(item)]
        done = _run(args, fail, secret.encode("ascii"))
    if done.returncode != 0:
        raise fail("tool_failed")


def clear_keychain(item: KeychainItem, fail: Fail) -> bool:
    """Remove the item: True when the tool removed it, False when it is known that there was none. On Linux without
    `lookup_before_clear` no token is read to find out, so the answer is never False there."""
    if keychain_tool() == "security":
        done = _run(["delete-generic-password", "-s", item.service, "-a", item.account], fail)
        if done.returncode == _MAC_MISSING:
            return False
    else:
        if item.lookup_before_clear and _lookup(item, fail) is None:
            return False
        done = _run(["clear", "service", item.service, *_attributes(item)], fail)
    if done.returncode != 0:
        raise fail("tool_failed")
    return True


def read_file(path: Path, fail: Fail) -> str:
    """The token file's text, which can be empty. It must be a regular file, owner-only and at most `FILE_MAX_BYTES`,
    and still the same file after the read."""
    before = None
    kind = "refused_file"
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        kind = "missing"
    except OSError:
        pass
    if before is None:
        raise fail(kind)
    if (
        not stat.S_ISREG(before.st_mode)
        or not platform_compat.owner_only(before, path)
        or before.st_size > FILE_MAX_BYTES
    ):
        raise fail("refused_file")
    data = after = fault = None
    try:
        data = safeio.read_bytes(path, FILE_MAX_BYTES)
        after = os.lstat(path)
    except FileNotFoundError:
        fault = "missing"
    except (OSError, ValueError):
        fault = "refused_file"
    if fault is not None:
        raise fail(fault)
    if data is None:
        raise fail("missing")
    identity = ("st_ino", "st_dev", "st_mode", "st_uid")
    if [getattr(after, name) for name in identity] != [getattr(before, name) for name in identity]:
        raise fail("refused_file")  # swapped between the checks and the read
    return _text(data, fail)


def write_file(path: Path, secret: str, fail: Fail) -> None:
    """Write `secret` and one newline as an owner-only file in an owner-only folder. `secret` is not checked: the
    caller passes non-empty ASCII with no newline."""
    written = False
    try:
        safeio.ensure_dir(path.parent)
        platform_compat.make_owner_only(path.parent, directory=True)
        data = (secret + "\n").encode("ascii")
        if platform_name() == "win32":
            # `write_new` writes in text mode, which turns the newline into CRLF there, and `read_file` refuses that
            safeio.replace_file(path, data)
        else:
            try:
                safeio.write_new(path, secret + "\n", 0o600)
            except FileExistsError:
                safeio.replace_file(path, data)
        platform_compat.make_owner_only(path, directory=False)
        written = True
    except (OSError, ValueError):
        pass  # raised below: the exception can hold the bytes to be written, and so a token
    if not written:
        raise fail("refused_file")


def remove_file(path: Path, fail: Fail) -> bool:
    """Remove whatever is at `path` without following a link: False when nothing is there."""
    there = removed = False
    try:
        there = os.path.lexists(path)
        if there:
            safeio.remove(path)
        removed = True
    except OSError:
        pass  # raised below, so nothing is chained
    if not removed:
        raise fail("tool_failed")
    return there
