"""Where a GitLab connection's token comes from (issue-279, C5 and Design §6).

An actor module, the GitLab copy of `ghe_auth.py`. A connection's `token` names one source (`keychain`, `file` or
`env:NAME`) and there is no fallback from one to another. A token is read from a keychain tool's stdout, a file or a
variable and handed to the caller: it is never written to `os.environ`, never put in argv, and never logged. Only
`store` writes a token: to the connection's `file` or its keychain item, through the tool's stdin, and never for an
`env:NAME`; `forget` removes one. Nothing here puts a token, its length or a prefix of it in an error:
`GitLabAuthError` names the source and the connection, and only its `fix` holds a path. `token_store` does the reading
and storing.

The keychain item's names and the token file's name are a storage format: they must never change.

It is imported only after a GitLab switch check, so with both switches off it is never imported.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, layers, pack, token_store

if TYPE_CHECKING:
    from agentflow.integrations_gitlab import GitLabConnection

SOURCE_NAMES = ("keychain", "file", "env")
KEYCHAIN_SERVICE = "agentflow-gitlab"
TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,512}")  # fullmatch, after one trailing "\n" is dropped; no prefix is checked
SOURCE = re.compile(r"keychain|file|env:[A-Z_][A-Z0-9_]{0,63}")  # fullmatch
_SHAPE = "1 to 512 ASCII letters, digits, `_`, `-` and `.`"
_REASONS = {
    "missing": "no token was found",
    "empty": "the token is empty",
    "malformed": f"the token is not {_SHAPE} on one line",
    "refused_file": "the token file was refused",
    "no_tool": "no keychain tool is available",
    "tool_failed": "the keychain tool failed",
    "env_source": "an environment variable is set outside agentflow",
}
_CACHE: dict[tuple[str, str, str, int | None], str] = {}
_LOCK = threading.Lock()


class GitLabAuthError(forge.HostError):
    """A token could not be read, saved or removed. `kind` is one of missing, empty, malformed, refused_file, no_tool,
    tool_failed and env_source (a store for an `env:NAME` source); `fix` is one line that says where the token goes,
    never a value."""

    def __init__(self, kind: str, fix: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.fix = fix


def account(conn: GitLabConnection) -> str:
    """`<hostname>/<path>`: the keychain account, and how a message names a connection."""
    return f"{conn.hostname}/{conn.path}"


def token_file(conn: GitLabConnection) -> Path:
    """`<user state root>/secrets/gitlab-<hash>.token`: a `path` holds slashes, so the name is a hash of `account`."""
    digest = hashlib.sha256(account(conn).encode("utf-8")).hexdigest()[:32]
    return pack.user_state_root() / "secrets" / f"gitlab-{digest}.token"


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
    if SOURCE.fullmatch(source):
        return f"the environment variable {source[4:]}"
    return "an unknown token source"


def _file_name(conn: GitLabConnection) -> str:
    """The token file's full path, for a fix."""
    try:
        return str(token_file(conn))
    except RuntimeError:  # no home directory
        return "the token file (set HOME or XDG_STATE_HOME)"


def _fix(kind: str, conn: GitLabConnection) -> str:
    who = account(conn)
    platform = token_store.platform_name()
    if kind == "no_tool":
        tool = token_store.keychain_tool()
        if tool is None:
            return f"This platform has no supported keychain; set the token of {who} to file or env:NAME."
        return f"Install `{tool}` so it is on PATH, or set the token of {who} to file or env:NAME."
    if kind == "tool_failed":
        return f"The keychain tool failed for {who}; check that the keychain is unlocked, then try again."
    if kind == "env_source":
        return f"Set {conn.token[4:]} for {who} in the environment that runs agentflow; agentflow stores nothing for it."
    if SOURCE.fullmatch(conn.token) is None:
        return f"Set the token of {who} in your user config to keychain, file or env:NAME (NAME in capitals, digits and `_`)."
    if conn.token == "file":
        path = _file_name(conn)
        if kind != "refused_file":
            private = "that only you can read" if platform == "win32" else "mode 0600"
            return f"Put a GitLab token for {who} ({_SHAPE}) on one line in {path} ({private}), or change its source."
        limit = f"at most {token_store.FILE_MAX_BYTES} bytes"
        if platform == "win32":
            return (f"Make {path} a regular file that only you can read, {limit}, or set the token of {who} to "
                    "env:NAME, which is simpler on Windows.")
        return f"Make {path} a regular file (not a symlink) that you own, mode 0600, {limit}."
    if conn.token == "keychain":
        if platform == "darwin":
            item = f"the keychain item {KEYCHAIN_SERVICE} (account {who})"
        else:
            item = (f"the keyring item with the attributes `service {KEYCHAIN_SERVICE}`, `host {conn.hostname}`, "
                    f"`path {conn.path}`")
        return f"Store a GitLab token for {who} ({_SHAPE}) in {item}, or change its source."
    return f"Set {conn.token[4:]} to a GitLab token for {who} ({_SHAPE}) in the environment that runs agentflow."


def _error(kind: str, conn: GitLabConnection) -> GitLabAuthError:
    text = f"GitLab token for {account(conn)} ({source_label(conn.token)}): {_REASONS[kind]}."
    return GitLabAuthError(kind, _fix(kind, conn), text)


def _checked(text: str, conn: GitLabConnection) -> str:
    """The whole value must be a `TOKEN`; the caller has already dropped the one trailing newline."""
    if not text:
        raise _error("empty", conn)
    if TOKEN.fullmatch(text) is None:
        raise _error("malformed", conn)
    return text


def _item(conn: GitLabConnection) -> token_store.KeychainItem:
    """The names of the connection's keychain item."""
    return token_store.KeychainItem(
        service=KEYCHAIN_SERVICE,
        account=account(conn),
        attributes=(("host", conn.hostname), ("path", conn.path)),
        label=f"agentflow GitLab {account(conn)}",
        lookup_before_clear=True,  # so `forget` answers False on Linux when there was no item
    )


def _token_path(conn: GitLabConnection) -> Path:
    """`token_file`, as a `GitLabAuthError` where there is none."""
    path = None
    try:
        path = token_file(conn)
    except RuntimeError:
        pass  # no home directory; raised below, so nothing is chained
    if path is None:
        raise _error("missing", conn)
    return path


def _read(conn: GitLabConnection) -> str:
    source = conn.token

    def fail(kind: str) -> GitLabAuthError:
        return _error(kind, conn)

    if source == "keychain":
        return _checked(token_store.read_keychain(_item(conn), fail), conn)
    if source == "file":
        return _checked(token_store.read_file(_token_path(conn), fail), conn)
    if SOURCE.fullmatch(source) is None:
        raise _error("malformed", conn)
    value = os.environ.get(source[4:])
    if value is None:
        raise _error("missing", conn)
    return _checked(value[:-1] if value.endswith("\n") else value, conn)


def _user_file_mtime() -> int | None:
    try:
        return layers.user_config_path().stat().st_mtime_ns
    except (OSError, RuntimeError):
        return None


def _identity(conn: GitLabConnection) -> tuple[str, str, str]:
    return (conn.hostname, conn.path, conn.token)


def token(conn: GitLabConnection) -> str:
    """The token from exactly `conn.token`, else `GitLabAuthError`. A token that was found is kept in memory for the
    process, keyed on the connection's host, path and source and the user file's mtime; a miss or an error is never
    kept."""
    key = (*_identity(conn), _user_file_mtime())
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    found = _read(conn)
    with _LOCK:
        _CACHE[key] = found
    return found


def drop_cached(conn: GitLabConnection) -> None:
    """A rejected token leaves the cache, so the next `token` reads its source again. Never raises."""
    identity = _identity(conn)
    with _LOCK:
        for key in [key for key in _CACHE if key[:3] == identity]:
            _CACHE.pop(key, None)


def store(conn: GitLabConnection, token: str) -> None:
    """Save `token` in the connection's source (never an `env:NAME`). One that is not a `TOKEN`, or that starts with
    `-`, is refused before any process runs or file is made, so nothing in it can break out of a tool's input."""
    if not isinstance(token, str) or TOKEN.fullmatch(token) is None or token.startswith("-"):
        raise _error("malformed", conn)
    if SOURCE.fullmatch(conn.token) is None:
        raise _error("malformed", conn)
    if conn.token.startswith("env:"):
        raise _error("env_source", conn)

    def fail(kind: str) -> GitLabAuthError:
        return _error(kind, conn)

    if conn.token == "file":
        token_store.write_file(_token_path(conn), token, fail)
    else:
        token_store.save_keychain(_item(conn), token, fail)
    drop_cached(conn)


def forget(conn: GitLabConnection) -> bool:
    """Remove the connection's stored token: True when one was removed, False when there was none. An `env:NAME` is
    never touched."""
    drop_cached(conn)
    if conn.token not in ("keychain", "file"):
        return False

    def fail(kind: str) -> GitLabAuthError:
        return _error(kind, conn)

    if conn.token == "file":
        return token_store.remove_file(_token_path(conn), fail)
    return token_store.clear_keychain(_item(conn), fail)
