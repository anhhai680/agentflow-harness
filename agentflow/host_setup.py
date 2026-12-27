"""Which repositories need a connection (connect-hosts H1): the name of a host agentflow doesn't know, and the rows
Integrations lists.

This module is pure: it reads no file, clock or process. An `origin` can hold a password, so only a checked hostname,
organization and project path come out of it.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from agentflow import forge, integrations, integrations_gitlab

_BUILT_IN = ("github.com", "gitlab.com", "dev.azure.com", "visualstudio.com")  # and every name under them
_NAME = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)+")
_NAME_MAX = 253
_FIXED_HOSTNAMES = {"azure_devops": "dev.azure.com", "gitlab": "gitlab.com"}
_PROJECT_KINDS = (forge.GITLAB, forge.GITLAB_ENTERPRISE, None)  # the rows that name their projects


@dataclass(frozen=True)
class UnknownHost:
    hostname: str  # lower-cased
    organization: str  # the owner, or the GitLab group path; "" when not connectable
    kind: str | None  # "github_enterprise" | "gitlab_enterprise", guessed from the name; None = can't tell
    connectable: bool  # False: agentflow can't use this form of address, or no parser accepts its names
    project: str = ""  # the full path, "" when the GitLab path rule refuses it


@dataclass(frozen=True)
class SetupRepo:
    name: str
    remote: forge.Remote | None  # origin, parsed with the known hosts
    unknown: UnknownHost | None
    forge_set: bool  # the merged config's forge.host is not "auto"
    parked: integrations.Parked | None
    azure_hostname: str = ""  # the host of `origin` an Azure DevOps connection is on
    boards_project: str | None = None  # the pack's Azure Boards project on another forge; None on Azure Repos


def _accepts(kind: str, hostname: str, organization: str) -> bool:
    """Does `kind`'s connection parser take these names?"""
    if kind == "azure_devops":
        return bool(integrations.parse_connections([{"url": f"https://dev.azure.com/{organization}"}])[0])
    if kind == "github_enterprise":
        entry = {"hostname": hostname, "organization": organization, "token": "keychain"}
        return bool(integrations.parse_ghe_connections([entry])[0])
    entry = {"path": organization, "token": "keychain"}
    if kind == "gitlab_enterprise":
        entry["hostname"] = hostname
    return bool(integrations_gitlab.parse_connections(kind, [entry])[0])


def _hostname(url: str) -> str | None:
    """The lower-cased host name `url` names, or None: a path, a `file://` URL, or anything that is not a host name."""
    if "://" in url:
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return None
        if parts.scheme.lower() == "file":
            return None
        authority, rest = parts.netloc, parts.path + parts.query + parts.fragment
    else:  # the scp form, `[user@]host:path`; with a "/" before the ":" it is a path
        authority, colon, rest = url.partition(":")
        if not colon or "/" in authority:
            return None
    if "@" in rest:  # a password holding ":", "/", "?" or "#" ends the address early, so this "host" may be part of it
        return None
    host = authority.rpartition("@")[2].partition(":")[0]
    if not host.isascii() or len(host) > _NAME_MAX:  # ASCII first: lower() turns a Kelvin sign into a plain "k"
        return None
    host = host.lower()
    return host if _NAME.fullmatch(host) else None


def _is_alias(host: str) -> bool:
    """A last label that is no top-level domain, such as `github.com-work`: an SSH alias."""
    last = host.rpartition(".")[2]
    return not (last.isalpha() or last.startswith("xn--"))


def _guess(host: str) -> str | None:
    if host.startswith("github.") or host.endswith(".ghe.com"):
        return forge.GITHUB_ENTERPRISE
    if host.startswith("gitlab."):
        return forge.GITLAB_ENTERPRISE
    return None


def unknown_host(url: object, enterprise_hosts: frozenset[str] = frozenset(),
                 gitlab_hosts: frozenset[str] = frozenset()) -> UnknownHost | None:
    """The host of `url` when agentflow doesn't know it, else None: a URL `Remote.parse` recognises, a known or built-in
    host, an alias (a name with no dot among them) or a value with no host name. It never raises."""
    if not isinstance(url, str) or forge.Remote.parse(url, enterprise_hosts, gitlab_hosts) is not None:
        return None
    host = _hostname(url)
    if host is None or _is_alias(host) or host in {name.lower() for name in enterprise_hosts | gitlab_hosts}:
        return None
    if any(host == name or host.endswith(f".{name}") for name in _BUILT_IN):
        return None
    named = frozenset({host})
    for kind, remote in ((forge.GITHUB_ENTERPRISE, forge.Remote.parse(url, named)),
                         (forge.GITLAB_ENTERPRISE, forge.Remote.parse(url, gitlab_hosts=named))):
        if remote is not None and _accepts(kind, host, remote.owner):
            return UnknownHost(host, remote.owner, _guess(host), True, _project(remote))
    return UnknownHost(host, "", _guess(host), False)


def _project(remote: forge.Remote) -> str:
    """`owner/repo` as `origin` spells it, "" when the GitLab path rule refuses it."""
    path = f"{remote.owner}/{remote.name}"
    return path if _accepts("gitlab", "", path) else ""


def _checked(kind: str, hostname: str, organization: str) -> tuple[str, str]:
    """The two names as they may leave the server: "" for one that `kind`'s connection parser refuses."""
    if kind in _FIXED_HOSTNAMES:
        hostname = _FIXED_HOSTNAMES[kind]
    elif not _accepts(kind, hostname, "name"):
        hostname = ""
    if not _accepts(kind, "host.invalid", organization):
        organization = ""
    return hostname, organization


def _parked_entry(repo: SetupRepo) -> tuple[str, str, str, str, str] | None:
    """(kind, hostname, organization, state, GitLab project or "") of the host `repo` is parked on; None for none, or for GitHub, which needs
    no connection."""
    if repo.parked is None or repo.parked.host == "github":
        return None
    kind = repo.parked.host
    state = "off" if repo.parked.line == integrations.PARKED_LINE[kind] else "no_connection"
    hostname = organization = project = ""
    remote_host = forge.AZURE_REPOS if kind == "azure_devops" else kind
    if repo.remote is not None and repo.remote.host == remote_host:
        hostname = repo.remote.hostname
        organization = repo.remote.org if kind == "azure_devops" else repo.remote.owner
        if kind in _PROJECT_KINDS:
            project = _project(repo.remote)
    elif repo.forge_set and repo.unknown is not None and kind != "azure_devops":  # its owner is no Azure organization
        hostname, organization, project = repo.unknown.hostname, repo.unknown.organization, repo.unknown.project
    return (kind, *_checked(kind, hostname, organization), state, project)


def _unknown_entry(repo: SetupRepo) -> tuple[str | None, str, str, str, str] | None:
    """(kind, hostname, organization, state, project) of `repo`'s unknown host, when a connection could serve it."""
    found = repo.unknown
    if found is None or not found.connectable or repo.forge_set:
        return None
    hostname, organization = found.hostname, found.organization
    if found.kind is not None:  # a name that says nothing has passed either parser already
        hostname, organization = _checked(found.kind, hostname, organization)
    return found.kind, hostname, organization, "unknown_host", found.project


def _azure_fields(repo: SetupRepo, hostname: str, organization: str) -> tuple[str, str | None]:
    """The hostname and project of `repo`'s `azure_devops` row: the host of `origin` when it is the organization's own,
    and the project as a connection would take it, "" for one the parser refuses."""
    if organization and repo.azure_hostname == f"{organization}.visualstudio.com".lower():
        hostname = repo.azure_hostname
    project = repo.boards_project
    if project:
        url = f"https://dev.azure.com/name/{urllib.parse.quote(project, safe='', errors='replace')}"
        if not (project.isprintable() and integrations.parse_connections([{"url": url}])[0]):
            project = ""
    return hostname, project


def served(repos: Iterable[SetupRepo], hostname: str, organization: str) -> list[str]:
    """The sorted names of the repositories the GitHub Enterprise connection of `hostname` and `organization` serves:
    those whose `origin` is on that pair, compared without case."""
    pair = (hostname.casefold(), organization.casefold())
    return sorted({repo.name for repo in repos
                   if repo.remote is not None and repo.remote.host == forge.GITHUB_ENTERPRISE
                   and (repo.remote.hostname.casefold(), repo.remote.owner.casefold()) == pair})


def gitlab_served(repos: Iterable[SetupRepo],
                  conns: Sequence[integrations_gitlab.GitLabConnection]) -> dict[int, list[str]]:
    """The sorted names of the repositories each GitLab connection serves, by its `index`: those whose `origin` is on its
    host, under the longest `path` that covers them. `conns` are of one kind; one that serves none is left out."""
    kinds = {conn.kind for conn in conns}
    found: dict[int, set[str]] = {}
    for repo in repos:
        remote = repo.remote
        if remote is None or remote.host not in kinds:
            continue
        conn = integrations_gitlab.match_path(conns, remote.hostname, f"{remote.owner}/{remote.name}")
        if conn is not None:
            found.setdefault(conn.index, set()).add(repo.name)
    return {index: sorted(names) for index, names in found.items()}


def setup_rows(repos: Iterable[SetupRepo]) -> list[dict]:
    """One `{"kind", "hostname", "organization", "project", "repos", "state"}` per kind, hostname, organization and
    project (both compared without case) and state, in first-seen order. `state` is `off`, `no_connection` or
    `unknown_host`. `project` is None when the whole organization is meant, a name for Azure Boards on another forge,
    and "" when the pack names none. A row of a GitLab kind or of an unknown one (None) also has `projects`: the sorted
    full paths of its repositories, none repeated ignoring case, without those the GitLab path rule refuses."""
    rows: dict[tuple[str | None, str, str, str | None, str], dict] = {}
    projects: dict[tuple[str | None, str, str, str | None, str], dict[str, str]] = {}
    for repo in repos:
        for entry in (_parked_entry(repo), _unknown_entry(repo)):
            if entry is None:
                continue
            kind, hostname, organization, state, path = entry
            project = None
            if kind == "azure_devops":
                hostname, project = _azure_fields(repo, hostname, organization)
            key = (kind, hostname, organization.casefold(), None if project is None else project.casefold(), state)
            row = rows.setdefault(key, {"kind": kind, "hostname": hostname, "organization": organization,
                                        "project": project, "repos": [], "state": state})
            row["repos"].append(repo.name)
            if path:
                projects.setdefault(key, {}).setdefault(path.casefold(), path)
    for key, row in rows.items():
        row["repos"].sort()
        if row["kind"] in _PROJECT_KINDS:
            row["projects"] = sorted(projects.get(key, {}).values())
    return list(rows.values())
