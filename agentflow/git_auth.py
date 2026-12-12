"""The scoped token header for the runner's own git calls to an HTTPS `origin` (Azure Repos: issue-157, slice A3,
proposal section 8 and C4; github.com: issue-177, spec C2).

An actor module. `env_for(repo)` is `{}` unless the host's switch is on and `origin` is that host's HTTPS remote: for
Azure DevOps, a user connection matches it and that connection's `git_auth` is `pat`; for GitHub, `origin` is
`https://github.com/...` and the user's `github.token` source gives a token. Then it is the three `GIT_CONFIG_*`
variables that give one `git` subprocess the token, never argv and never `.git/config`. `ado_auth`, `ado_http` and
`github_auth` are imported only after their switch and origin checks, so with a host off nothing of it loads and no
token is read. It never writes `os.environ`: a caller merges the result into the env of the one subprocess it starts.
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
_GITHUB_USER = "x-access-token:"  # what `github_auth.git_env` puts before the token
SOURCE_UNKNOWN = "unknown"  # `github_source` for a `github.token` that cannot be read
GITHUB_REJECTED_LINE = (
    "GitHub refused the token from {label} (github.token: {source}); replace it there or check that it may read "
    "this repository. No other source was tried."
)
GITHUB_NO_TOKEN_LINE = (
    "No GitHub token for git over HTTPS (github.token: {source}): set `github.token` in your user config, or run "
    "`gh auth login`."
)
_KEY = re.compile(r"GIT_CONFIG_KEY_[0-9]+")
_FAILED = "Authentication failed for '"  # git's words when a server answers 401 to a request
_NO_USER = "could not read Username for '"  # git's words when it has no credentials and may not prompt


def _git_error(text: str) -> Exception:
    from agentflow.gitops import GitError  # here: gitops will import this module

    return GitError(text)


def _github_https(url: object) -> bool:
    """True only for an `https` URL whose host is exactly `github.com` (any case): never a look-alike host, a
    different scheme, an ssh form or an enterprise server."""
    if not isinstance(url, str):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        return parts.scheme.lower() == "https" and parts.hostname == "github.com"
    except ValueError:
        return False


def _next_index() -> int:
    """Where the entry goes: after the runner's own `GIT_CONFIG_*` entries. A `GIT_CONFIG_COUNT` git itself would
    refuse is a `GitError`."""
    if "GIT_CONFIG_COUNT" not in os.environ:
        return 0
    held = os.environ["GIT_CONFIG_COUNT"]
    if _COUNT.fullmatch(held) is None:
        raise _git_error(GIT_CONFIG_COUNT_LINE)
    return int(held)


def env_for(repo: Path) -> dict[str, str]:
    """The variables to add to the env of one runner-owned `git` subprocess that talks to `repo`'s `origin`: `{}`, or
    exactly `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>`. An Azure Repos remote over HTTPS is
    answered by the Azure branch (when Azure DevOps is on), a `github.com` HTTPS remote by the GitHub branch (when
    GitHub is on); any other `origin` is `{}`. Each branch runs its checks in order, each only if the earlier passed,
    and loads nothing of its host before them. Raises `GitError` for a user file that cannot be read, a
    `GIT_CONFIG_COUNT` git itself would refuse, or a token that cannot be read."""
    try:
        switches = integrations_run.switches()
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    if not (switches.azure_devops or switches.github):
        return {}
    url = integrations_run._origin_url(repo)
    if not isinstance(url, str):
        return {}
    if switches.azure_devops:
        remote = forge.Remote.parse(url)
        if remote is not None and remote.host == forge.AZURE_REPOS:
            return _azure_env(url, remote)
    if switches.github and _github_https(url):
        return _github_env()
    return {}


def _github_env() -> dict[str, str]:
    """The GitHub branch: the user's `github.token` source, the runner's `GIT_CONFIG_COUNT`, then the token."""
    from agentflow import github_auth  # here: with GitHub off, nothing of it loads and no token is read

    try:
        source = github_auth.configured()
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    except github_auth.GitHubAuthError as exc:
        raise _git_error(f"{exc} {exc.fix}") from exc
    if source == "none":
        return {}
    index = _next_index()
    try:
        token = github_auth.token(source)
    except github_auth.GitHubAuthError as exc:
        raise _git_error(f"{exc} {exc.fix}") from exc
    if token is None:
        return {}
    return github_auth.git_env(token, index, github_auth.seam_scope() or github_auth.DEFAULT_SCOPE)


def github_source(repo: Path) -> str | None:
    """Which source would give `repo`'s `origin` its token (`github_auth.SOURCE_NAMES`, or `SOURCE_UNKNOWN` when
    `github.token` cannot be read), or None when GitHub's header does not apply (GitHub off, an origin that is not a
    `github.com` HTTPS remote, or switches that cannot be read). Reads no token and runs no program; never raises."""
    try:
        if not integrations_run.switches().github:
            return None
    except layers.LayerError:
        return None
    if not _github_https(integrations_run._origin_url(repo)):
        return None
    from agentflow import github_auth  # here: only a GitHub origin with GitHub on loads it

    try:
        return github_auth.source_name(github_auth.configured())
    except (layers.LayerError, github_auth.GitHubAuthError):
        return SOURCE_UNKNOWN


def _azure_env(url: str, remote: forge.Remote) -> dict[str, str]:
    """The Azure branch, for an Azure Repos remote: its URL scheme, a matching connection, its `git_auth` being
    `pat`, the runner's `GIT_CONFIG_COUNT`, then the token."""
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
    index = _next_index()
    from agentflow import ado_auth, ado_http  # here: with Azure off, nothing of Azure DevOps loads

    try:
        token = ado_auth.token(conn)
    except ado_auth.AdoAuthError as exc:
        raise _git_error(ado_auth.stop_text(exc)) from exc  # an Azure CLI error carries its fix: what the person does next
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
    if bearers:
        from agentflow import ado_http  # here: only a call that sent an Azure header has anything to scrub

        for token in bearers:
            text = ado_http.redact(text, token)
    for value in values:
        encoded = value[len(_BASIC):]
        try:
            secret = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            secret = None
        if secret is not None and secret.startswith(_GITHUB_USER):  # a GitHub entry: plain replacement, no import
            for form in (encoded, encoded.rstrip("="), secret, secret[len(_GITHUB_USER):]):
                if form:
                    text = text.replace(form, "[redacted]")
            continue
        from agentflow import ado_http  # here: only a call that sent an Azure header has anything to scrub

        text = ado_http.redact(text.replace(encoded, "[redacted]"), encoded)
        if secret is not None:
            text = ado_http.redact(text, secret.removeprefix(":"))
    return text


def explain(text: str, env: Mapping[str, str]) -> str:
    """`text` (git's output, already redacted) with one line in front when it is GitHub's authentication failing:
    the token `env` carried was refused (the cache is emptied, so the next call reads the source again), or no token
    was sent at all. Any other text, and every call with GitHub off, comes back unchanged. Reads the configured source's
    name only: no token lookup and no program. Never raises."""
    if _FAILED not in text and _NO_USER not in text:
        return text
    try:
        return _explain(text, env)
    except Exception:  # a message helper must never turn one failure into another
        return text


def _explain(text: str, env: Mapping[str, str]) -> str:
    if not integrations_run.switches().github:  # LayerError: the switches cannot be read, so nothing is explained
        return text
    from agentflow import github_auth  # here: with GitHub off, nothing of it loads

    scopes = [github_auth.DEFAULT_SCOPE]
    seam = github_auth.seam_scope()
    if seam is not None:
        scopes.append(seam)
    keys = {value for name, value in env.items() if _KEY.fullmatch(name)}
    sent = any(f"http.{scope}.extraheader" in keys for scope in scopes)
    try:
        source: str | None = github_auth.configured()
        label, name = github_auth.source_label(source), github_auth.source_name(source)
        unset = "unset" if source is None else name
    except (layers.LayerError, github_auth.GitHubAuthError):
        label, name, unset = "an unreadable source", SOURCE_UNKNOWN, SOURCE_UNKNOWN
    refused = any(f"{_FAILED}{scope}" in text for scope in scopes)
    unread = any(f"{_NO_USER}{scope.rstrip('/')}'" in text for scope in scopes)
    # A 401 to a request that carried the header (`http.<scope>.extraheader`) makes git ask for a username, so with a
    # header sent both of git's words mean the same thing: the server refused the token.
    if sent and (refused or unread):
        github_auth.forget()
        return f"{GITHUB_REJECTED_LINE.format(label=label, source=name)}\n{text}"
    if not sent and (unread or refused):
        return f"{GITHUB_NO_TOKEN_LINE.format(source=unset)}\n{text}"
    return text
