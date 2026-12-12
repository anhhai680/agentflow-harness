"""The scoped PAT header for the runner's own git calls to an Azure Repos HTTPS remote (issue-157, slice A3,
proposal section 8 and C4).

An actor module. `env_for(repo)` is `{}` unless Azure DevOps is on, `origin` is an Azure Repos HTTPS remote, a user
connection matches it and that connection's `git_auth` is `pat`; then it is the three `GIT_CONFIG_*` variables that
give one `git` subprocess the token, never argv and never `.git/config`. `ado_auth` and `ado_http` are imported only
after the switch check, so with Azure off nothing of Azure DevOps loads and no token is read. It never writes
`os.environ`: a caller merges the result into the env of the one subprocess it starts.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import urllib.parse
from collections.abc import Mapping
from pathlib import Path

from agentflow import forge, integrations, integrations_run, layers

GIT_CONFIG_COUNT_LINE = "GIT_CONFIG_COUNT in agentflow's environment is not a number from 0 to 999; fix or unset it."

_COUNT = re.compile(r"(0|[1-9][0-9]{0,2})")
_VALUE = re.compile(r"GIT_CONFIG_VALUE_[0-9]+")
_BASIC = "Authorization: Basic "
_BEARER = "Authorization: Bearer "


def _git_error(text: str) -> Exception:
    from agentflow.gitops import GitError  # here: gitops will import this module

    return GitError(text)


def env_for(repo: Path) -> dict[str, str]:
    """The variables to add to the env of one runner-owned `git` subprocess that talks to `repo`'s `origin`: `{}`, or
    exactly `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>`. The checks run in this order, each
    only if the earlier passed: the Azure switch, `origin` (an Azure Repos remote over HTTPS), a matching
    connection, its `git_auth` being `pat`, the runner's `GIT_CONFIG_COUNT`, then the token. Raises `GitError` for a
    user file that cannot be read, a `GIT_CONFIG_COUNT` git itself would refuse, or a token that cannot be read."""
    try:
        if not integrations_run.switches().azure_devops:
            return {}
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    url = integrations_run._origin_url(repo)
    remote = forge.Remote.parse(url)
    if remote is None or remote.host != forge.AZURE_REPOS or not isinstance(url, str):
        return {}
    try:
        if urllib.parse.urlsplit(url).scheme.lower() != "https":
            return {}
    except ValueError:
        return {}
    try:
        conns, _ = integrations.parse_connections(layers.load_user_settings().azure_devops.get("connections"))
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    try:
        conn = integrations.match(conns, remote.org, remote.project or None)
    except integrations.Tie:
        return {}
    if conn is None or conn.git_auth != "pat":
        return {}
    index = 0
    if "GIT_CONFIG_COUNT" in os.environ:
        held = os.environ["GIT_CONFIG_COUNT"]
        if _COUNT.fullmatch(held) is None:
            raise _git_error(GIT_CONFIG_COUNT_LINE)
        index = int(held)
    from agentflow import ado_auth, ado_http  # here: with Azure off, nothing of Azure DevOps loads

    try:
        token = ado_auth.token(conn)
    except ado_auth.AdoAuthError as exc:
        # an az_* error's fix ("run `az login`") is what the person needs on a stopped run; it never holds a value
        raise _git_error(f"{exc} {exc.fix}" if exc.kind.startswith("az_") else str(exc)) from exc
    env = ado_auth.git_env(conn, token, index)
    if ado_http._seam_port() is not None:  # the test seam: the header's scope is the seam's URL, as ado_http's is
        env[f"GIT_CONFIG_KEY_{index}"] = f"http.{ado_http.base_url(conn)}.extraheader"
    return env


def redact(text: str, env: Mapping[str, str]) -> str:
    """`text` with the token `env` (a result of `env_for`) carries, and its base64 forms, replaced by `[redacted]`: for
    a `GitError` built from git's output, before it reaches an event, a stop or a log. `{}` leaves `text` alone."""
    held = [value for name, value in env.items() if _VALUE.fullmatch(name)]
    values = [value for value in held if value.startswith(_BASIC)]
    bearers = [value[len(_BEARER):] for value in held if value.startswith(_BEARER)]
    if not values and not bearers:
        return text
    from agentflow import ado_http  # here: only a call that sent a header has anything to scrub

    for token in bearers:
        text = ado_http.redact(text, token)
    for value in values:
        encoded = value[len(_BASIC):]
        text = ado_http.redact(text.replace(encoded, "[redacted]"), encoded)
        try:
            secret = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            continue
        text = ado_http.redact(text, secret.removeprefix(":"))
    return text
