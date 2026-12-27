"""The scoped token header for the runner's own git calls to an HTTPS `origin` (Azure Repos: issue-157, slice A3,
proposal section 8 and C4; github.com: issue-177, spec C2; GitLab: issue-280, C7 and Design §4).

An actor module. `env_for(repo)` is `{}` unless the host's switch is on and `origin` is that host's HTTPS remote: for
Azure DevOps, a user connection matches it and that connection's `git_auth` is `pat`; for GitHub, `origin` is
`https://github.com/...` and the user's `github.token` source gives a token; for GitHub Enterprise (github-enterprise-e2),
`origin` is an `https` remote on a connection's host and organization and that connection's `git_auth` is `token`; for
GitLab, on gitlab.com or a self-managed server, `origin` is an `https` remote that a connection's path holds and that
connection's `git_auth` is `token`.
Then it is the three `GIT_CONFIG_*` variables that give one `git` subprocess the token, never argv and never
`.git/config`. `ado_auth`, `ado_http`, `github_auth`, `ghe_auth` and `gitlab_auth` are imported only after their switch
and origin checks, so with a host off nothing of it loads and no token is read. It never writes `os.environ`: a caller
merges the result into the env of the one subprocess it starts.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, integrations, integrations_gitlab, integrations_run, layers

if TYPE_CHECKING:
    from agentflow.config import Config

GIT_CONFIG_COUNT_LINE = "GIT_CONFIG_COUNT in agentflow's environment is not a number from 0 to 999; fix or unset it."

_COUNT = re.compile(r"(0|[1-9][0-9]{0,2})")
_VALUE = re.compile(r"GIT_CONFIG_VALUE_[0-9]+")
_BASIC = "Authorization: Basic "
_BEARER = "Authorization: Bearer "
_GITHUB_USER = "x-access-token:"  # what `github_auth.git_env` puts before the token
_GITLAB_USER = "oauth2:"  # the user name GitLab takes a token under
SOURCE_UNKNOWN = "unknown"  # `github_source` for a `github.token` that cannot be read
GITHUB_REJECTED_LINE = (
    "GitHub refused the token from {label} (github.token: {source}); replace it there or check that it may read "
    "this repository. No other source was tried."
)
GITHUB_NO_TOKEN_LINE = (
    "No GitHub token for git over HTTPS (github.token: {source}): set `github.token` in your user config, or run "
    "`gh auth login`."
)
GHE_REJECTED_LINE = (
    "GitHub Enterprise ({who}) refused the token the runner sent; replace it (github_enterprise.connections) or "
    "check that it may read this repository. No other source was tried."
)
GITLAB_REJECTED_LINE = (
    "GitLab ({who}) refused the token the runner sent; see the `gitlab token` row of `agentflow doctor`. "
    "No other source was tried."
)
_KEY = re.compile(r"GIT_CONFIG_KEY_[0-9]+")
_SEAM = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/")  # the test seams' one accepted form
_EXTRAHEADER = re.compile(r"http\.(.+)\.extraheader")
_HOST_SCOPE = re.compile(r"https://([^/]+)/")  # a header scope that is a host and nothing more
_GITHUB_SCOPE = "https://github.com/"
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
    GitHub is on), then the GitHub Enterprise and GitLab branches (when theirs is); any other `origin` is `{}`. Each
    branch runs its checks in order, each only if the earlier passed, and loads nothing of its host before them. Raises
    `GitError` for a user file that cannot be read, a `GIT_CONFIG_COUNT` git itself would refuse, or a token that cannot
    be read."""
    try:
        switches = integrations_run.switches()
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    gitlab = switches.gitlab or switches.gitlab_enterprise
    if not (switches.azure_devops or switches.github or switches.github_enterprise or gitlab):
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
    if switches.github_enterprise:
        env = _ghe_env(url)
        if env:
            return env
    if gitlab:
        return _gitlab_env(url, switches)
    return {}


def _scheme_https(url: str) -> bool:
    try:
        return urllib.parse.urlsplit(url).scheme.lower() == "https"
    except ValueError:
        return False


def _ghe_connection(url: str) -> integrations.GheConnection | None:
    """The user's GitHub Enterprise connection that serves `url`: an `https` remote on a connection's host whose owner
    is its organization. Each check runs only if the earlier passed; it reads no token. Raises `layers.LayerError`."""
    if not _scheme_https(url):
        return None
    remote = forge.Remote.parse(url, integrations_run.enterprise_hosts())
    if remote is None or remote.host != forge.GITHUB_ENTERPRISE:
        return None
    conns, _ = integrations.parse_ghe_connections(layers.load_user_settings().github_enterprise.get("connections"))
    return integrations.match_ghe(conns, remote.hostname, remote.owner)


def _header_env(token: str, index: int, scope: str, user: str = _GITHUB_USER) -> dict[str, str]:
    """The three variables that give one `git` subprocess `token` for `scope`, as the password of `user` (by default
    the same header GitHub's is)."""
    header = base64.b64encode(f"{user}{token}".encode()).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": str(index + 1),
        f"GIT_CONFIG_KEY_{index}": f"http.{scope}.extraheader",
        f"GIT_CONFIG_VALUE_{index}": f"{_BASIC}{header}",
    }


def _seam(name: str) -> str | None:
    """`http://127.0.0.1:<port>/` when the test seam is on (`AGENTFLOW_TESTING` is `1`) and the variable `name` is
    exactly that form with a port from 1 to 65535; None otherwise."""
    if os.environ.get("AGENTFLOW_TESTING") != "1":
        return None
    found = _SEAM.fullmatch(os.environ.get(name, ""))
    if found is None or int(found.group(1)) > 65535:
        return None
    return found.group(0)


def _ghe_seam_scope() -> str | None:
    """The test seam of GitHub Enterprise's header scope (`AGENTFLOW_GHE_GIT_BASE`), as `github_auth.seam_scope` is
    GitHub's; `github_auth` is not imported."""
    return _seam("AGENTFLOW_GHE_GIT_BASE")


def ghe_header(hostname: str, token: str) -> dict[str, str]:
    """The variables that give one `git` subprocess `token` for the GitHub Enterprise host `hostname`, after the
    runner's own `GIT_CONFIG_*` entries. It reads no user file. Raises `GitError` for a `GIT_CONFIG_COUNT` git itself
    would refuse."""
    index = _next_index()
    return _header_env(token, index, _ghe_seam_scope() or f"https://{hostname}/")


def _ghe_env(url: str) -> dict[str, str]:
    """The GitHub Enterprise branch: an `https` remote on a connection's host and organization, that connection's
    `git_auth` being `token`, the token, then its header."""
    try:
        conn = _ghe_connection(url)
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    if conn is None or conn.git_auth != "token":
        return {}
    from agentflow import ghe_auth  # here: with GitHub Enterprise off, nothing of it loads and no token is read

    try:
        token = ghe_auth.token(conn)
    except ghe_auth.GhEnterpriseAuthError as exc:
        raise _git_error(f"{exc} {exc.fix}") from exc
    return ghe_header(conn.hostname, token)


def ghe_source(repo: Path) -> str | None:
    """Which source would give `repo`'s `origin` its token: `credential_manager` for a connection that leaves git to
    the credential manager, else `ghe_auth.SOURCE_NAMES`; None when GitHub Enterprise's header does not apply (it is
    off, `origin` is not an `https` remote that matches a connection, or the user file cannot be read). Reads no token
    and runs no program; never raises."""
    try:
        if not integrations_run.switches().github_enterprise:
            return None
        url = integrations_run._origin_url(repo)
        conn = _ghe_connection(url) if isinstance(url, str) else None
    except layers.LayerError:
        return None
    if conn is None:
        return None
    if conn.git_auth != "token":
        return "credential_manager"
    from agentflow import ghe_auth  # here: only a matching connection loads it

    return ghe_auth.source_name(conn.token)


def _gitlab_connection(url: str, switches: integrations.Switches) -> integrations_gitlab.GitLabConnection | None:
    """The user's GitLab connection that serves `url`: an `https` remote on gitlab.com or a connection's host, whose
    switch is on, and whose project one connection's path holds. Each check runs only if the earlier passed; it reads no
    token. Raises `layers.LayerError`."""
    if not _scheme_https(url):
        return None
    remote = forge.Remote.parse(url, integrations_run.enterprise_hosts(), integrations_run.gitlab_hosts())
    if remote is None or remote.host not in integrations.GITLAB_KINDS or not getattr(switches, remote.host):
        return None
    raw = getattr(layers.load_user_settings(), remote.host).get("connections")
    conns, _ = integrations_gitlab.parse_connections(remote.host, raw)
    return integrations_gitlab.match_path(conns, remote.hostname, f"{remote.owner}/{remote.name}")


def _gitlab_seam_scope() -> str | None:
    """The test seam of GitLab's header scope (`AGENTFLOW_GITLAB_GIT_BASE`)."""
    return _seam("AGENTFLOW_GITLAB_GIT_BASE")


def gitlab_header(hostname: str, token: str) -> dict[str, str]:
    """The variables that give one `git` subprocess `token` for the GitLab host `hostname`, after the runner's own
    `GIT_CONFIG_*` entries. It reads no user file. Raises `GitError` for a `GIT_CONFIG_COUNT` git itself would
    refuse."""
    index = _next_index()
    return _header_env(token, index, _gitlab_seam_scope() or f"https://{hostname}/", _GITLAB_USER)


def _gitlab_env(url: str, switches: integrations.Switches) -> dict[str, str]:
    """The GitLab branch: a connection that serves `url`, its `git_auth` being `token`, the runner's
    `GIT_CONFIG_COUNT`, then the token."""
    try:
        conn = _gitlab_connection(url, switches)
    except layers.LayerError as exc:
        raise _git_error(str(exc)) from exc
    if conn is None or conn.git_auth != "token":
        return {}
    _next_index()  # a `GIT_CONFIG_COUNT` git would refuse stops here, before any token is read
    from agentflow import gitlab_auth  # here: with GitLab off, nothing of it loads and no token is read

    try:
        token = gitlab_auth.token(conn)
    except gitlab_auth.GitLabAuthError as exc:
        raise _git_error(f"{exc} {exc.fix}") from exc
    return gitlab_header(conn.hostname, token)


def gitlab_source(repo: Path) -> str | None:
    """Which source would give `repo`'s `origin` its token: `credential_manager` for a connection that leaves git to
    the credential manager, else `gitlab_auth.SOURCE_NAMES`; None when GitLab's header does not apply (it is off,
    `origin` is not an `https` remote that matches a connection, or the user file cannot be read). Reads no token and
    runs no program that could; never raises."""
    try:
        switches = integrations_run.switches()
        if not (switches.gitlab or switches.gitlab_enterprise):
            return None
        url = integrations_run._origin_url(repo)
        conn = _gitlab_connection(url, switches) if isinstance(url, str) else None
    except layers.LayerError:
        return None
    if conn is None:
        return None
    if conn.git_auth != "token":
        return "credential_manager"
    from agentflow import gitlab_auth  # here: only a matching connection loads it

    return gitlab_auth.source_name(conn.token)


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


def host_facts(cfg: Config, repo: Path) -> dict[str, str]:
    """What a run's `run_started` records about its hosts, each only when it exists: the server of its own the run
    begins on (`ghe_host`, `gitlab_host`: the connection's hostname) and the name of the source of each git token
    (`github_git_auth`, `ghe_git_auth`, `gitlab_git_auth`). Never a token: it reads none."""
    ghe = integrations.GHE in integrations.needs(cfg.hosts)
    ghe_conn = integrations_run.ghe_connection_for(repo, cfg) if ghe else None
    gitlab_conn = integrations_run.gitlab_connection_for(repo, cfg)  # None, and nothing read, for another forge
    facts = {
        "github_git_auth": github_source(repo),
        "ghe_host": ghe_conn.hostname if ghe_conn else None,
        "ghe_git_auth": ghe_source(repo) if ghe else None,
        "gitlab_host": gitlab_conn.hostname if gitlab_conn else None,
        "gitlab_git_auth": gitlab_source(repo) if gitlab_conn else None,
    }
    return {name: value for name, value in facts.items() if value is not None}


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
    _next_index()  # a `GIT_CONFIG_COUNT` git would refuse stops here, before any token is read
    from agentflow import ado_auth  # here: with Azure off, nothing of Azure DevOps loads

    try:
        token = ado_auth.token(conn)
    except ado_auth.AdoAuthError as exc:
        raise _git_error(ado_auth.stop_text(exc)) from exc  # an Azure CLI error carries its fix: what the person does next
    return azure_header(conn, token, url)


def _as_spelled(conn: integrations.Connection, url: str | None) -> integrations.Connection:
    """`conn` with its organization as the path of `url` spells it: git matches a header's path by case, and Azure
    DevOps does not. A path that starts with something else leaves `conn` as it is."""
    try:
        first = urllib.parse.unquote(urllib.parse.urlsplit(url or "").path.lstrip("/").split("/", 1)[0])
    except ValueError:
        return conn
    return replace(conn, org=first) if first.isascii() and first.lower() == conn.org else conn


def azure_header(conn: integrations.Connection, token: str, url: str | None) -> dict[str, str]:
    """The variables that give one `git` subprocess `token` for `conn`'s organization at `url` (its `origin`), after
    the runner's own `GIT_CONFIG_*` entries. It reads no user file, so a connection that is not saved yet has one.
    Raises `GitError` for a `GIT_CONFIG_COUNT` git itself would refuse."""
    index = _next_index()
    conn = _as_spelled(conn, url)
    from agentflow import ado_auth, ado_http  # here: with Azure off, nothing of Azure DevOps loads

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
        user = next((u for u in (_GITHUB_USER, _GITLAB_USER) if secret is not None and secret.startswith(u)), None)
        if user is not None:  # a GitHub or GitLab entry: plain replacement, no import
            for form in (encoded, encoded.rstrip("="), secret, secret[len(user):]):
                if form:
                    text = text.replace(form, "[redacted]")
            continue
        from agentflow import ado_http  # here: only a call that sent an Azure header has anything to scrub

        text = ado_http.redact(text.replace(encoded, "[redacted]"), encoded)
        if secret is not None:
            text = ado_http.redact(text, secret.removeprefix(":"))
    return text


def explain(text: str, env: Mapping[str, str]) -> str:
    """`text` (git's output, already redacted) with one line in front when it is a host's authentication failing: the
    GitHub Enterprise, GitLab or GitHub token `env` carried was refused (the cache is emptied, so the next call reads the
    source again), or no GitHub token was sent at all. Any other text comes back unchanged. Reads the configured sources'
    names only: no token lookup and no program. Never raises."""
    if _FAILED not in text and _NO_USER not in text:
        return text
    try:
        explained = _explain_ghe(text, env)
        if explained is None:
            explained = _explain_gitlab(text, env)
        return _explain(text, env) if explained is None else explained
    except Exception:  # a message helper must never turn one failure into another
        return text


def _refused_scope(text: str, scope: str) -> bool:
    return f"{_FAILED}{scope}" in text or f"{_NO_USER}{scope.rstrip('/')}'" in text


def _explain_ghe(text: str, env: Mapping[str, str]) -> str | None:
    """GitHub Enterprise's line in front of `text` when `env` sent a GitHub Enterprise header (a `http.<scope>.extraheader`
    whose scope is a connection's host, or the GHE seam) and git's words name that scope; the cached tokens of the
    connections it covers are dropped, so the next call reads the source again. None for anything else, and then
    nothing of GitHub Enterprise has been imported."""
    github_seam = _seam("AGENTFLOW_GITHUB_GIT_BASE")
    scopes = []
    for name, value in env.items():
        found = _EXTRAHEADER.fullmatch(value) if _KEY.fullmatch(name) else None
        if found is not None and found[1] not in (_GITHUB_SCOPE, github_seam):
            scopes.append(found[1])
    if not scopes:
        return None
    seam = _ghe_seam_scope()
    hosts = integrations_run.enterprise_hosts()  # LayerError: the user file cannot be read, so nothing is explained
    for scope in scopes:
        host_scope = _HOST_SCOPE.fullmatch(scope)
        if scope != seam and not (host_scope is not None and host_scope[1] in hosts):
            continue  # another host's header (Azure Repos', say)
        if _refused_scope(text, scope):
            return _ghe_line(text, scope, None if scope == seam or host_scope is None else host_scope[1])
    return None


def _ghe_line(text: str, scope: str, hostname: str | None) -> str:
    from agentflow import ghe_auth  # here: only a GitHub Enterprise header that git refused loads it

    conns, _ = integrations.parse_ghe_connections(layers.load_user_settings().github_enterprise.get("connections"))
    covered = [conn for conn in conns if hostname is None or conn.hostname == hostname]
    for conn in covered:
        ghe_auth.drop_cached(conn)
    if len(covered) == 1:
        who = ghe_auth.account(covered[0])
    else:
        who = hostname or scope.removeprefix("http://").rstrip("/")
    return f"{GHE_REJECTED_LINE.format(who=who)}\n{text}"


def _explain_gitlab(text: str, env: Mapping[str, str]) -> str | None:
    """GitLab's line in front of `text` when `env` sent a GitLab header (its value is the only one with the `oauth2`
    user) and git's words name that header's scope. None for anything else, and then nothing of GitLab has been
    imported."""
    for name, key in env.items():
        found = _EXTRAHEADER.fullmatch(key) if _KEY.fullmatch(name) else None
        if found is None:
            continue
        value = env.get(name.replace("_KEY_", "_VALUE_"), "")
        if not value.startswith(_BASIC):
            continue
        sent = base64.b64decode(value[len(_BASIC):])  # a bad value raises into `explain`, which leaves the text alone
        if sent.startswith(_GITLAB_USER.encode()) and _refused_scope(text, found[1]):
            return _gitlab_line(text, found[1])
    return None


def _gitlab_line(text: str, scope: str) -> str:
    """The line for a refused GitLab header; the cached tokens of the connections `scope` covers are dropped, so the
    next call reads the source again. The test seam's scope is no host's, so it covers every connection."""
    from agentflow import gitlab_auth  # here: only a GitLab header that git refused loads it

    host_scope = _HOST_SCOPE.fullmatch(scope)
    hostname = None if host_scope is None else host_scope[1]
    settings = layers.load_user_settings()  # LayerError: nothing is explained
    covered = [
        conn
        for kind in integrations.GITLAB_KINDS
        for conn in integrations_gitlab.parse_connections(kind, getattr(settings, kind).get("connections"))[0]
        if hostname is None or conn.hostname == hostname
    ]
    for conn in covered:
        gitlab_auth.drop_cached(conn)
    if len(covered) == 1:
        who = gitlab_auth.account(covered[0])
    else:
        who = hostname or scope.removeprefix("http://").rstrip("/")
    return f"{GITLAB_REJECTED_LINE.format(who=who)}\n{text}"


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
