"""The actor beside `integrations.py` (issue-156, slice A2): it reads the user file's switches, the repository's
`origin` and the user's connections, and hands them to the pure rules. It imports no host module.

`switches()` reads the user file on every call, so a switch the dashboard flips takes effect in a running process
without a restart. `resolve` runs one `git remote get-url origin` per repository path per process. Nothing here
reads a token.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, integrations, layers
from agentflow.integrations import Connection, Hosts, Parked, Switches

if TYPE_CHECKING:
    from agentflow.config import Config

_ORIGINS: dict[Path, str | None] = {}  # the `origin` URL of each repository path asked about, None for no origin
_GIT_TIMEOUT_S = 10


def switches() -> Switches:
    """The host switches in the user file now. Raises the `layers.LayerError` of a user file that cannot be read or
    holds a value `layers.switch_values` refuses; there is no cache."""
    settings = layers.load_user_settings()
    github, azure = layers.switch_values({"github": settings.github, "azure_devops": settings.azure_devops})
    return Switches(github, azure)


def _origin_url(repo: Path) -> str | None:
    """`origin`'s URL for `repo`, asked once per process per resolved path; None when there is none or git fails."""
    try:
        key = Path(repo).resolve()
    except (OSError, RuntimeError):
        key = Path(repo)
    if key in _ORIGINS:
        return _ORIGINS[key]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    url: str | None
    try:
        done = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo, env=env, timeout=_GIT_TIMEOUT_S,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        url = done.stdout.strip() if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        url = None
    _ORIGINS[key] = url or None
    return _ORIGINS[key]


def resolve(repo: Path, forge_key: str, tracker_key: str) -> Hosts:
    """The forge and tracker `repo` uses, from its `origin` and the two config keys. Raises only
    `integrations.resolve_hosts`' `ValueError`."""
    return integrations.resolve_hosts(forge_key, tracker_key, forge.host_of(_origin_url(repo)))


def connection_for(repo: Path, cfg: Config) -> Connection | None:
    """The user's connection that serves `repo`'s pair, or None: nothing matches, two match equally (`validate`
    reports the tie), or the pair needs no Azure DevOps. An `azure_repos` forge is matched by `origin`'s
    organization and project; a GitHub forge with an `azure_boards` tracker, by `azure_boards.project` (an unset
    project matches nothing). Only the user file's connections count. It reads no token."""
    hosts = cfg.hosts
    if "azure_devops" not in integrations.needs(hosts):
        return None
    conns, _ = integrations.parse_connections(layers.load_user_settings().azure_devops.get("connections"))
    try:
        if hosts.forge == "azure_repos":
            remote = forge.Remote.parse(_origin_url(repo))
            if remote is None or remote.host != forge.AZURE_REPOS:
                return None
            return integrations.match(conns, remote.org, remote.project or None)
        block = cfg.merged.get("azure_boards")
        project = block.get("project") if isinstance(block, dict) else None
        if not isinstance(project, str) or not project:
            return None
        return integrations.match_project(conns, project)
    except integrations.Tie:
        return None


def parked(cfg: Config, repo: Path) -> Parked | None:
    """Why `repo` is parked (`integrations.verdict` of its pair, the user file's switches now and its connection), or
    None when it is usable. It fails closed: a `LayerError` from `switches()` propagates."""
    found = integrations.verdict(cfg.hosts, switches(), connection_for(repo, cfg))
    return found if isinstance(found, Parked) else None
