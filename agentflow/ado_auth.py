"""Where an Azure DevOps personal access token (PAT) comes from, and how it is stored, forgotten and sent to git
(issue-156, slice A2; proposal section 5 and C4).

An actor module, imported only when Azure is on. A connection names one source (`keychain`, `file` or `env:NAME`)
and there is no fallback from one to another. A token is read from a keychain tool's stdout and written only to its
stdin, never put in argv, so `ps` shows nothing. Nothing here puts a token, its length or a prefix of it in an error:
`AdoAuthError` names the source and the organization only.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from agentflow import pack, safeio
from agentflow.forge import HostError
from agentflow.integrations import Connection

KEYCHAIN_SERVICE = "agentflow-ado"
TOOL_TIMEOUT_S = 10
FILE_MAX_BYTES = 4096
_ORG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,49}")
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_READ = re.compile(r"[A-Za-z0-9]{1,4096}")  # ASCII letters and digits only (`[0-9]`, never `\d`)
_STORE = re.compile(r"[A-Za-z0-9]{20,256}")
_MAC_MISSING = 44  # `security`'s exit status for an item that is not there
_BUS = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")  # what `secret-tool` needs to reach the session's keyring
_REASONS = {
    "missing": "no token was found",
    "empty": "the token is empty",
    "malformed": "the token is not ASCII letters and digits only",
    "refused_file": "the token file was refused",
    "no_tool": "no keychain tool is available",
    "tool_failed": "the keychain tool failed",
    "env_source": "a token that comes from an environment variable is never stored",
}


class AdoAuthError(HostError):
    """A token could not be found, stored or forgotten. `kind` is one of missing, empty, malformed, refused_file,
    no_tool, tool_failed and env_source; `fix` is one line that names the source and the organization, never a value."""

    def __init__(self, kind: str, fix: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.fix = fix


def token_file(org: str) -> Path:
    """`<user state root>/secrets/ado-<org>.token`."""
    return pack.user_state_root() / "secrets" / f"ado-{org}.token"


def _platform() -> str:
    return sys.platform


def _source(conn: Connection) -> tuple[str, str]:
    """(source, label): `keychain`, `file` or `env`, and how messages name it. An unknown source is named by no
    value at all (a connection built by hand could hold anything, even a PAT, in `token`)."""
    if conn.token == "keychain":
        return "keychain", "the keychain"
    if conn.token == "file":
        return "file", f"the token file ado-{conn.org}.token"
    name = conn.token[4:] if conn.token.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        return "env", f"the environment variable {name}"
    return "unknown", "an unknown token source"


def _tool_name() -> str | None:
    platform = _platform()
    if platform == "darwin":
        return "security"
    if platform.startswith("linux"):
        return "secret-tool"
    return None


def _fix(kind: str, conn: Connection) -> str:
    source, label = _source(conn)
    org = conn.org
    if kind == "env_source":
        return (
            f"Set {label} to the token for organization {org} in the environment of the process that runs agentflow; "
            "a token from there is never stored."
        )
    if kind == "no_tool":
        tool = _tool_name()
        if tool is None:
            return f"This platform has no supported keychain; set the connection for {org} to file or env:NAME."
        return f"Install `{tool}` so it is on PATH, or set the connection for {org} to file or env:NAME."
    if kind == "tool_failed":
        return f"The keychain tool failed for organization {org}; check that the keychain is unlocked, then try again."
    if kind == "refused_file":
        return (
            f"Make {label} a regular file (not a symlink) that you own, mode 0600, at most {FILE_MAX_BYTES} bytes, "
            f"for organization {org}."
        )
    if kind == "malformed" and source == "file":
        return f"{label.capitalize()} must hold the token on one line, ASCII letters and digits only, and nothing else."
    if kind == "malformed":
        return f"Replace the token for organization {org} in {label} with one of ASCII letters and digits only."
    where = {"keychain": "Your settings → Integrations", "file": "Your settings → Integrations"}.get(source)
    if where:
        return f"Store a token for organization {org} in {where}; it goes in {label}."
    return f"Set {label} to a token for organization {org}."


def _error(kind: str, conn: Connection) -> AdoAuthError:
    label = _source(conn)[1]
    text = f"Azure DevOps token for organization {conn.org} ({label}): {_REASONS[kind]}."
    return AdoAuthError(kind, _fix(kind, conn), text)


def _checked(text: str, conn: Connection) -> str:
    if not text:
        raise _error("empty", conn)
    if _READ.fullmatch(text) is None:
        raise _error("malformed", conn)
    return text


def _find(name: str, conn: Connection) -> str:
    """The tool on `PATH` as an absolute path: a relative entry (a `.`, an empty one) never finds one."""
    found = shutil.which(name)
    if not found or not os.path.isabs(found):
        raise _error("no_tool", conn)
    return found


def _run(conn: Connection, args: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """The platform's keychain tool with `args`: bounded, a minimal environment, stdin closed unless given."""
    name = _tool_name()
    if name is None:
        raise _error("no_tool", conn)
    exe = _find(name, conn)
    env = {"PATH": os.environ.get("PATH", "")}
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    if name == "secret-tool":
        env.update({key: os.environ[key] for key in _BUS if key in os.environ})
    try:
        feed = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        return subprocess.run([exe, *args], capture_output=True, timeout=TOOL_TIMEOUT_S, env=env, **feed)
    except (subprocess.SubprocessError, OSError) as exc:
        raise _error("tool_failed", conn) from exc


def _keychain_get(conn: Connection) -> bytes | None:
    """The stored value's bytes, or None when the keychain has none for this organization."""
    if _tool_name() == "security":
        done = _run(conn, ["find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", conn.org, "-w"])
        if done.returncode == _MAC_MISSING:
            return None
    else:
        done = _run(conn, ["lookup", "service", KEYCHAIN_SERVICE, "org", conn.org])
        if done.returncode == 1 and not done.stdout:
            return None
    if done.returncode != 0:
        raise _error("tool_failed", conn)
    return done.stdout


def _read_keychain(conn: Connection) -> str:
    raw = _keychain_get(conn)
    if raw is None:
        raise _error("missing", conn)
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise _error("malformed", conn) from None
    return _checked(text[:-1] if text.endswith("\n") else text, conn)


def _read_file(conn: Connection) -> str:
    path = token_file(conn.org)
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", conn) from None
    except OSError:
        raise _error("refused_file", conn) from None
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_size > FILE_MAX_BYTES
    ):
        raise _error("refused_file", conn)
    try:
        data = safeio.read_bytes(path, FILE_MAX_BYTES)
        after = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", conn) from None
    except (OSError, ValueError):
        raise _error("refused_file", conn) from None
    if data is None:
        raise _error("missing", conn)
    identity = ("st_ino", "st_dev", "st_mode", "st_uid")
    if [getattr(after, name) for name in identity] != [getattr(before, name) for name in identity]:
        raise _error("refused_file", conn)  # swapped between the checks and the read
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise _error("malformed", conn) from None
    # exactly one trailing newline is dropped; a CR, a blank line or a second line stays and fails `_checked`
    return _checked(text[:-1] if text.endswith("\n") else text, conn)


def token(conn: Connection) -> str:
    """The connection's token from its own source, or `AdoAuthError`."""
    source = _source(conn)[0]
    if source == "keychain":
        return _read_keychain(conn)
    if source == "file":
        return _read_file(conn)
    if source == "env":
        value = os.environ.get(conn.token[4:])
        if value is None:
            raise _error("missing", conn)
        return _checked(value, conn)
    raise _error("malformed", conn)


def store(conn: Connection, pat: str) -> None:
    """Save `pat` in the connection's source (never an `env:NAME`). A PAT that is not 20 to 256 ASCII letters and
    digits is refused before any process runs or file is made, so nothing in it can break out of a tool's input."""
    if not isinstance(pat, str) or _STORE.fullmatch(pat) is None:
        raise _error("malformed", conn)
    source = _source(conn)[0]
    if source == "env":
        raise _error("env_source", conn)
    if source == "file":
        _store_file(conn, pat)
        return
    if source != "keychain" or _ORG.fullmatch(conn.org) is None:
        raise _error("malformed", conn)
    if _tool_name() == "security":
        line = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {conn.org} -w {pat}\n"
        done = _run(conn, ["-i"], line.encode("ascii"))
    else:
        label = f"agentflow Azure DevOps {conn.org}"
        args = ["store", "--label", label, "service", KEYCHAIN_SERVICE, "org", conn.org]
        done = _run(conn, args, pat.encode("ascii"))
    if done.returncode != 0:
        raise _error("tool_failed", conn)


def _store_file(conn: Connection, pat: str) -> None:
    path = token_file(conn.org)
    try:
        safeio.ensure_dir(path.parent)
        os.chmod(path.parent, 0o700)
        try:
            safeio.write_new(path, pat + "\n", 0o600)
        except FileExistsError:
            safeio.replace_file(path, (pat + "\n").encode("ascii"))
        os.chmod(path, 0o600)
    except (OSError, ValueError):
        raise _error("refused_file", conn) from None


def forget(conn: Connection, remaining: Sequence[Connection]) -> bool:
    """Remove the connection's stored token: True when one was removed, False when it was kept (a connection in
    `remaining` names the same organization and source: the token is per organization) or there was none. An
    `env:NAME` is never touched."""
    source = _source(conn)[0]
    if source in ("env", "unknown"):
        return False
    if any(other.org == conn.org and other.token == conn.token for other in remaining):
        return False
    if source == "file":
        path = token_file(conn.org)
        try:
            if not os.path.lexists(path):
                return False
            safeio.remove(path)
        except OSError:
            raise _error("tool_failed", conn) from None
        return True
    if _tool_name() == "security":
        done = _run(conn, ["delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", conn.org])
        if done.returncode == _MAC_MISSING:
            return False
    else:
        if _keychain_get(conn) is None:
            return False
        done = _run(conn, ["clear", "service", KEYCHAIN_SERVICE, "org", conn.org])
    if done.returncode != 0:
        raise _error("tool_failed", conn)
    return True


def git_env(conn: Connection, token: str, index: int = 0) -> dict[str, str]:
    """The three variables that give one `git` subprocess the PAT for the organization's URL, through git's
    environment configuration: never argv (where `ps` shows it) and never `.git/config`. The entry sits at `index`
    (after the caller's own `GIT_CONFIG_*` entries), and the count is `index + 1`. Pure."""
    scope = conn.origin + (f"/{conn.org}" if conn.origin == "https://dev.azure.com" else "")
    header = base64.b64encode(f":{token}".encode()).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": str(index + 1),
        f"GIT_CONFIG_KEY_{index}": f"http.{scope}/.extraheader",
        f"GIT_CONFIG_VALUE_{index}": f"Authorization: Basic {header}",
    }
