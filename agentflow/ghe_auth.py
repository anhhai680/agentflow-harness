"""Where a GitHub Enterprise connection's token comes from (github-enterprise spec section 4 and C6).

An actor module, the GitHub Enterprise copy of `github_auth.py` keyed by connection. A connection's `token` names one
source (`keychain`, `file` or `env:NAME`) and there is no fallback from one to another, and no `gh auth token`. A token
is read from a keychain tool's stdout or a file and handed to the caller: it is never written to `os.environ`, never
put in argv, and never logged. Only `store` writes a token (the dashboard's panel): to the connection's `file` or its
keychain item, through the tool's stdin, and never for an `env:NAME`; `forget` removes one and reads none. Nothing
else here writes. Nothing here puts a token, its length or a prefix of it in an
error: `GhEnterpriseAuthError` names the source and the connection only.

It is imported only after a GitHub Enterprise switch check (doctor, and later the git and forge seams), never by
`run_env`, `state`, `pipeline`, `integrations` or `integrations_run`: with the switch off it is never imported.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, layers, pack, platform_compat, safeio

if TYPE_CHECKING:
    from agentflow.integrations import GheConnection

KEYCHAIN_SERVICE = "agentflow-ghe"
TOOL_TIMEOUT_S = 10  # the keychain tool
FILE_MAX_BYTES = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,255}")  # fullmatch, after one trailing "\n" is dropped
SOURCE = re.compile(r"keychain|file|env:[A-Z_][A-Z0-9_]{0,63}")  # fullmatch; `validate` uses it too
SOURCE_NAMES = ("keychain", "file", "env")  # every value `source_name` can return
GH_TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_SAFE_NAME = re.compile(r"[A-Za-z0-9.-]{1,253}")  # a hostname or an organization: nothing that breaks a tool's input
_MAC_MISSING = 44  # `security`'s exit status for an item that is not there
_BUS = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")  # what `secret-tool` needs to reach the session's keyring
_REASONS = {
    "missing": "no token was found",
    "empty": "the token is empty",
    "malformed": "the token is not 1 to 255 ASCII letters, digits, `_` and `-` on one line",
    "refused_file": "the token file was refused",
    "no_tool": "no keychain tool is available",
    "tool_failed": "the keychain tool failed",
    "env_source": "an environment variable is set outside agentflow",
}
_CACHE: dict[tuple[str, str, str, int | None], str] = {}
_LOCK = threading.Lock()


class GhEnterpriseAuthError(forge.HostError):
    """A token could not be found or saved. `kind` is one of missing, empty, malformed, refused_file, no_tool,
    tool_failed and env_source (a store for an `env:NAME` source);
    `fix` is one line that names the source and the connection, never a value."""

    def __init__(self, kind: str, fix: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.fix = fix


def account(conn: GheConnection) -> str:
    """`<hostname>/<organization>`: the keychain account, and how a message names a connection."""
    return f"{conn.hostname}/{conn.organization}"


def token_file(conn: GheConnection) -> Path:
    """`<user state root>/secrets/ghe-<hostname>-<organization>.token`."""
    return pack.user_state_root() / "secrets" / f"ghe-{conn.hostname}-{conn.organization}.token"


def token_variable(hostname: str) -> str:
    """The variable `gh` reads the token from for `hostname` (D9): GH_TOKEN for a `*.ghe.com` subdomain,
    GH_ENTERPRISE_TOKEN for any other (Enterprise Server) host. Pure; `hostname` is already validated."""
    return "GH_TOKEN" if hostname.endswith(".ghe.com") else "GH_ENTERPRISE_TOKEN"


def gh_env(conn: GheConnection, token: str, parent: Mapping[str, str]) -> dict[str, str]:
    """The environment of one `gh` call for `conn`: a copy of `parent` without any of `GH_TOKEN_VARIABLES` and
    `GH_HOST`, plus `GH_HOST` and `token_variable(conn.hostname)` from the connection. So the connection's token is
    the only one present, whichever variable `gh` reads for the host. Pure: it writes no `os.environ`."""
    drop = {*GH_TOKEN_VARIABLES, "GH_HOST"}
    env = {name: value for name, value in parent.items() if name not in drop}
    env["GH_HOST"] = conn.hostname
    env[token_variable(conn.hostname)] = token
    return env


def _platform() -> str:
    return sys.platform


def _tool_name() -> str | None:
    platform = _platform()
    if platform == "darwin":
        return "security"
    if platform.startswith("linux"):
        return "secret-tool"
    return None


def source_name(source: str) -> str:
    """What an event or a doctor row may print for a source: a `SOURCE_NAMES` member. `env:NAME` is `env`."""
    if source in ("keychain", "file"):
        return source
    return "env" if source.startswith("env:") else "keychain"


def source_label(source: str) -> str:
    """How a message names a source. A value that is no source at all is named by no text of it."""
    if source == "keychain":
        return f"the keychain ({KEYCHAIN_SERVICE})"
    if source == "file":
        return "the token file"
    name = source[4:] if source.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        return f"the environment variable {name}"
    return "an unknown token source"


def _label(conn: GheConnection) -> str:
    """`source_label` of the connection's source, with the file's own name (it depends on the connection)."""
    if conn.token == "file":
        return f"the token file {token_file(conn).name}"
    return source_label(conn.token)


def _fix(kind: str, conn: GheConnection) -> str:
    who = account(conn)
    label = _label(conn)
    name = source_name(conn.token) if SOURCE.fullmatch(conn.token) else "unknown"
    if kind == "no_tool":
        tool = _tool_name()
        if tool is None:
            return f"This platform has no supported keychain; set the token of {who} to file or env:NAME."
        return f"Install `{tool}` so it is on PATH, or set the token of {who} to file or env:NAME."
    if kind == "refused_file":
        return f"Make {label} for {who} a regular file (not a symlink) that you own, mode 0600, at most {FILE_MAX_BYTES} bytes."
    if kind == "env_source":
        return f"{label} for {who} is read from the environment; set it there (agentflow stores nothing for it)."
    if kind == "tool_failed":
        return f"The keychain tool failed for {who}; check that the keychain is unlocked, then try again."
    if name == "unknown":
        return f"Set the token of {who} in your user config to keychain, file or env:NAME (NAME in capitals, digits and `_`)."
    if kind == "malformed":
        return f"Replace the token from {label} for {who} with one of ASCII letters, digits, `_` and `-` only."
    if name == "env":
        return f"Set {label[len('the environment variable '):]} to a GitHub Enterprise token for {who} in the environment that runs agentflow."
    if name == "file":
        return f"Put a GitHub Enterprise token for {who} on one line in {label} (mode 0600), or change its source."
    return f"Store a GitHub Enterprise token for {who} in the keychain item {KEYCHAIN_SERVICE} (account {who}), or change its source."


def _error(kind: str, conn: GheConnection) -> GhEnterpriseAuthError:
    text = f"GitHub Enterprise token for {account(conn)} ({_label(conn)}): {_REASONS[kind]}."
    return GhEnterpriseAuthError(kind, _fix(kind, conn), text)


def _checked(text: str, conn: GheConnection) -> str:
    """One trailing newline is dropped, then the whole value must be a `TOKEN`."""
    text = text[:-1] if text.endswith("\n") else text
    if not text:
        raise _error("empty", conn)
    if TOKEN.fullmatch(text) is None:
        raise _error("malformed", conn)
    return text


def _decoded(raw: bytes, conn: GheConnection) -> str:
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise _error("malformed", conn) from None
    return _checked(text, conn)


def _find(name: str, conn: GheConnection) -> str:
    """The tool on `PATH` as an absolute path: a relative entry (a `.`, an empty one) never finds one."""
    found = shutil.which(name)
    if not found or not os.path.isabs(found):
        raise _error("no_tool", conn)
    return found


def _run(conn: GheConnection, args: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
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


def _keychain_get(conn: GheConnection) -> bytes | None:
    """The stored value's bytes, or None when the keychain has none."""
    if _tool_name() == "security":
        done = _run(conn, ["find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account(conn), "-w"])
        if done.returncode == _MAC_MISSING:
            return None
    else:
        done = _run(conn, ["lookup", "service", KEYCHAIN_SERVICE, "host", conn.hostname, "org", conn.organization])
        if done.returncode == 1 and not done.stdout:
            return None
    if done.returncode != 0:
        raise _error("tool_failed", conn)
    return done.stdout


def _read_keychain(conn: GheConnection) -> str:
    raw = _keychain_get(conn)
    if raw is None:
        raise _error("missing", conn)
    return _decoded(raw, conn)


def _read_file(conn: GheConnection) -> str:
    path = token_file(conn)
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", conn) from None
    except OSError:
        raise _error("refused_file", conn) from None
    if (
        not stat.S_ISREG(before.st_mode)
        or not platform_compat.owner_only(before, path)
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
    return _decoded(data, conn)


def _read(conn: GheConnection) -> str:
    source = conn.token
    if source == "keychain":
        return _read_keychain(conn)
    if source == "file":
        return _read_file(conn)
    name = source[4:] if source.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        value = os.environ.get(name)
        if value is None:
            raise _error("missing", conn)
        return _checked(value, conn)
    raise _error("malformed", conn)


def _user_file_mtime() -> int | None:
    try:
        return layers.user_config_path().stat().st_mtime_ns
    except (OSError, RuntimeError):
        return None


def _identity(conn: GheConnection) -> tuple[str, str, str]:
    return (conn.hostname, conn.organization, conn.token)


def token(conn: GheConnection) -> str:
    """The token from exactly `conn.token`, else `GhEnterpriseAuthError`. No source falls back to another and no `gh`
    is run. A token that was found is kept in memory for the process, keyed on the connection's host, organization and
    source and the user file's mtime; a miss or an error is never kept."""
    key = (*_identity(conn), _user_file_mtime())
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    found = _read(conn)
    with _LOCK:
        _CACHE[key] = found
    return found


def drop_cached(conn: GheConnection) -> None:
    """A rejected token leaves the cache, so the next `token` reads its source again. Never raises."""
    identity = _identity(conn)
    with _LOCK:
        for key in [key for key in _CACHE if key[:3] == identity]:
            _CACHE.pop(key, None)


def store(conn: GheConnection, pat: str) -> None:
    """Save `pat` in the connection's source (never an `env:NAME`). A PAT that is not a `TOKEN`, or that starts with
    `-`, is refused before any process runs or file is made, so nothing in it can break out of a tool's input."""
    if not isinstance(pat, str) or TOKEN.fullmatch(pat) is None or pat.startswith("-"):
        raise _error("malformed", conn)
    if conn.token.startswith("env:"):
        raise _error("env_source", conn)
    if conn.token == "file":
        _store_file(conn, pat)
    elif conn.token == "keychain" and _SAFE_NAME.fullmatch(conn.hostname) and _SAFE_NAME.fullmatch(conn.organization):
        if _tool_name() == "security":
            line = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {account(conn)} -w {pat}\n"
            done = _run(conn, ["-i"], line.encode("ascii"))
        else:
            label = f"agentflow GitHub Enterprise {account(conn)}"
            args = ["store", "--label", label, "service", KEYCHAIN_SERVICE, "host", conn.hostname, "org", conn.organization]
            done = _run(conn, args, pat.encode("ascii"))
        if done.returncode != 0:
            raise _error("tool_failed", conn)
    else:
        raise _error("malformed", conn)
    drop_cached(conn)


def _store_file(conn: GheConnection, pat: str) -> None:
    path = token_file(conn)
    try:
        safeio.ensure_dir(path.parent)
        platform_compat.make_owner_only(path.parent, directory=True)
        try:
            safeio.write_new(path, pat + "\n", 0o600)
        except FileExistsError:
            safeio.replace_file(path, (pat + "\n").encode("ascii"))
        platform_compat.make_owner_only(path, directory=False)
    except (OSError, ValueError):
        raise _error("refused_file", conn) from None


def forget(conn: GheConnection, remaining: Sequence[GheConnection]) -> bool:
    """Remove the connection's stored token: True when the source was cleared, False when it was kept (a connection in
    `remaining` has the same host, organization and source: the token is per connection) or there was none. An
    `env:NAME` is never touched, and no token is read."""
    drop_cached(conn)
    if conn.token not in ("keychain", "file"):
        return False
    if any(_identity(other) == _identity(conn) for other in remaining):
        return False
    if conn.token == "file":
        path = token_file(conn)
        try:
            if not os.path.lexists(path):
                return False
            safeio.remove(path)
        except OSError:
            raise _error("tool_failed", conn) from None
        return True
    if _tool_name() == "security":
        done = _run(conn, ["delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account(conn)])
        if done.returncode == _MAC_MISSING:
            return False
    else:
        done = _run(conn, ["clear", "service", KEYCHAIN_SERVICE, "host", conn.hostname, "org", conn.organization])
    if done.returncode != 0:
        raise _error("tool_failed", conn)
    return True
