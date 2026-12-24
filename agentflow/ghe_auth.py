"""Where a GitHub Enterprise connection's token comes from (github-enterprise spec section 4 and C6).

An actor module, the GitHub Enterprise copy of `github_auth.py` keyed by connection. A connection's `token` names one
source (`keychain`, `file` or `env:NAME`) and there is no fallback from one to another, and no `gh auth token`. A token
is read from a keychain tool's stdout or a file and handed to the caller: it is never written to `os.environ`, never
put in argv, and never logged. Only `store` writes a token (the dashboard's panel): to the connection's `file` or its
keychain item, through the tool's stdin, and never for an `env:NAME`; `forget` removes one and reads none. Nothing
else here writes. Nothing here puts a token, its length or a prefix of it in an
error: `GhEnterpriseAuthError` names the source and the connection only. `token_store` does the reading and storing:
it runs the keychain tool and handles the token file.

It is imported only after a GitHub Enterprise switch check (doctor, and later the git and forge seams), never by
`run_env`, `state`, `pipeline`, `integrations` or `integrations_run`: with the switch off it is never imported.
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, layers, pack, token_store

if TYPE_CHECKING:
    from agentflow.integrations import GheConnection

KEYCHAIN_SERVICE = "agentflow-ghe"
TOOL_TIMEOUT_S = token_store.TOOL_TIMEOUT_S  # the keychain tool
FILE_MAX_BYTES = token_store.FILE_MAX_BYTES
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,255}")  # fullmatch, after one trailing "\n" is dropped
SOURCE = re.compile(r"keychain|file|env:[A-Z_][A-Z0-9_]{0,63}")  # fullmatch; `validate` uses it too
SOURCE_NAMES = ("keychain", "file", "env")  # every value `source_name` can return
GH_TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_SAFE_NAME = re.compile(r"[A-Za-z0-9.-]{1,253}")  # a hostname or an organization: nothing that breaks a tool's input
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


def _item(conn: GheConnection) -> token_store.KeychainItem:
    """The names of the connection's keychain item."""
    return token_store.KeychainItem(
        service=KEYCHAIN_SERVICE,
        account=account(conn),
        attributes=(("host", conn.hostname), ("org", conn.organization)),
        label=f"agentflow GitHub Enterprise {account(conn)}",
    )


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
        tool = token_store.keychain_tool()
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
    """The whole value must be a `TOKEN`; the caller has already dropped the one trailing newline."""
    if not text:
        raise _error("empty", conn)
    if TOKEN.fullmatch(text) is None:
        raise _error("malformed", conn)
    return text


def _read(conn: GheConnection) -> str:
    source = conn.token

    def fail(kind: str) -> GhEnterpriseAuthError:
        return _error(kind, conn)

    if source == "keychain":
        return _checked(token_store.read_keychain(_item(conn), fail), conn)
    if source == "file":
        return _checked(token_store.read_file(token_file(conn), fail), conn)
    name = source[4:] if source.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        value = os.environ.get(name)
        if value is None:
            raise _error("missing", conn)
        return _checked(value[:-1] if value.endswith("\n") else value, conn)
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

    def fail(kind: str) -> GhEnterpriseAuthError:
        return _error(kind, conn)

    if conn.token == "file":
        token_store.write_file(token_file(conn), pat, fail)
    elif conn.token == "keychain" and _SAFE_NAME.fullmatch(conn.hostname) and _SAFE_NAME.fullmatch(conn.organization):
        token_store.save_keychain(_item(conn), pat, fail)
    else:
        raise _error("malformed", conn)
    drop_cached(conn)


def forget(conn: GheConnection, remaining: Sequence[GheConnection]) -> bool:
    """Remove the connection's stored token: True when the source was cleared, False when it was kept (a connection in
    `remaining` has the same host, organization and source: the token is per connection) or there was none. An
    `env:NAME` is never touched, and no token is read."""
    drop_cached(conn)
    if conn.token not in ("keychain", "file"):
        return False
    if any(_identity(other) == _identity(conn) for other in remaining):
        return False

    def fail(kind: str) -> GhEnterpriseAuthError:
        return _error(kind, conn)

    if conn.token == "file":
        return token_store.remove_file(token_file(conn), fail)
    return token_store.clear_keychain(_item(conn), fail)
