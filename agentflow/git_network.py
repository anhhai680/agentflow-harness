"""The `git` flags of a call to `origin`: `NETWORK`, and with no token header, the user's own credential settings.

Every runner-owned `git` call to `origin` runs with `NETWORK`: `HARDENED`, no credential helper and no gc or
maintenance. A helper is cleared because a repository's own `.git/config` is writable by an agent, and a `credential.helper`
planted there would run as the runner. When `git_auth.env_for` handed the call a token header, nothing else is
needed. When it handed nothing (`git_auth: credential_manager`, or a GitHub source of `none`) the call would have no
credentials at all, so `network_args` puts back the `credential.*` settings of the user's own files: `system` and
`global` scope (and the `unknown` scope Apple's git gives its bundled `osxkeychain` file), never `local`, `worktree`
or `command`. It reads nothing from the repository's own config and runs no credential program itself.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from agentflow.guards import HARDENED

NETWORK = (*HARDENED, "-c", "credential.helper=", "-c", "gc.auto=0", "-c", "maintenance.auto=false")

_TRUSTED_SCOPES = frozenset({"system", "global", "unknown"})
_KEEP_ENV = frozenset({"GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM"})  # where the user's files are
_TIMEOUT_S = 10
_MAX_SETTINGS = 64


def carries_header(env: Mapping[str, str]) -> bool:
    """True when `env` has a `http.<scope>.extraheader` entry whose value is an `Authorization` header: the shape
    `git_auth.env_for` gives. A header of the user's own environment counts too, which keeps the helper cleared."""
    for name, key in env.items():
        if name.startswith("GIT_CONFIG_KEY_") and key.endswith(".extraheader"):
            if env.get("GIT_CONFIG_VALUE_" + name[len("GIT_CONFIG_KEY_"):], "").startswith("Authorization: "):
                return True
    return False


def user_credential_args(repo: Path) -> tuple[str, ...]:
    """`-c credential.<...>=<value>` for each `credential.*` setting of the user's system and global files, in
    order; `()` when there are none or git cannot say. Never raises."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in _KEEP_ENV}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(["git", *HARDENED, "config", "--show-scope", "-z", "--get-regexp", r"^credential\."],
                              cwd=repo, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return ()
    if proc.returncode != 0:
        return ()
    fields = proc.stdout.split("\0")
    args: list[str] = []
    for scope, entry in zip(fields[0::2], fields[1::2], strict=False):  # `<scope>\0<key>\n<value>\0`
        key, _, value = entry.partition("\n")
        if scope not in _TRUSTED_SCOPES or not key or "=" in key or any(c.isspace() for c in key):
            continue
        args += ["-c", f"{key}={value}"]
        if len(args) >= 2 * _MAX_SETTINGS:
            break
    return tuple(args)


def network_args(repo: Path, env: Mapping[str, str]) -> tuple[str, ...]:
    """The flags for one call to `repo`'s `origin` run with `env` (a result of `gitops._origin_env`): `NETWORK`, and
    when `env` carries no token header, the user's own credential settings after it."""
    if carries_header(env):
        return NETWORK
    return (*NETWORK, *user_credential_args(repo))
