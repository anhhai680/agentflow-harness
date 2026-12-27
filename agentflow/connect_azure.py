"""Azure DevOps's side of Connect (connect-hosts H3): `doctor`'s own checks on a connection that is not saved yet, and
what the form says about each one that failed.

An actor module, imported only for an Azure DevOps request. It reads no user file.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from agentflow import ado_http, doctor, doctor_azure, forge, integrations, integrations_run
from agentflow.config import Config
from agentflow.doctor import Check
from agentflow.integrations import Connection

PROJECTS_MAX = 8  # the most projects one request probes

_POLICY_DETAIL = "an organization or tenant policy refused the token"  # `doctor`'s words for a policy refusal
_CERTIFICATE = ("Ask IT for the company's CA certificate and add it to the system trust store. agentflow never skips "
                "this check.")
_NETWORK = "Check your network, VPN and proxy, then press Connect again."
_TOKEN_PAGE = "open_token_page"


@dataclass(frozen=True)
class _ProjectCheck(Check):
    """A scope row of one project that is not ok: its fix names the project, which a connection for a whole
    organization does not."""

    project: str = ""


def connect_fix(row: Check, conn: Connection, *, others_ok: bool = False) -> tuple[str, str | None]:
    """`(fix, action)` for a row that is not ok, as the Connect form words it: `action` is what the form's button does,
    or None. `others_ok`: the same token is accepted by another organization of the request."""
    az = conn.token == integrations.AZ_CLI
    detail = row.detail
    for scope in doctor.SCOPES:  # a warning about a scope starts with its name
        detail = detail.removeprefix(f"{scope}: ")
    if detail == _POLICY_DETAIL:
        if az:
            return "Ask your organization's administrator which sign-in its policy allows.", None
        return "Your organization doesn't allow this token. Use the Azure CLI sign-in instead.", "use_az_cli"
    if detail == ado_http.TLS_MESSAGE:
        return _CERTIFICATE, None
    if row.name == "ado token valid":
        # a sign-in page in place of a 401 is `refused`
        refused = detail in (ado_http.MESSAGES["auth"], ado_http.MESSAGES["refused"])
        missing = detail == ado_http.MESSAGES["not_found"]
        if (refused or missing) and others_ok and not az:
            return (f"This token works for the other organizations but not for {conn.org}. Leave {conn.org} out and "
                    "connect it with its own token, or paste a token that covers all of them.", "drop_organization")
        if refused and az:
            return (f"The account you are signed in with can't use {conn.org}. Run `az login --tenant <the "
                    "organization's tenant>`, then press Connect again.", None)
        if refused:
            return (f"The token is expired, revoked or made for another organization. Make a new one for {conn.org} "
                    "and paste it here.", _TOKEN_PAGE)
        if missing:
            return f"Azure DevOps has no organization {conn.org}, or you can't see it. Check the address.", None
    if row.name == "ado scopes":
        project = getattr(row, "project", "") or conn.project or "the project"
        if detail.startswith("missing the "):
            return ("Add what is missing on the token page, then press Connect again. Your token is still in the "
                    "field.", _TOKEN_PAGE)
        if "may not use " in detail:
            return f"Ask a project administrator for access to {project}.", None
        if detail == ado_http.MESSAGES["not_found"]:
            return f"You can't see {project} or its repository. Ask a project administrator for access.", None
    if row.name == "ado git auth":
        if az:
            return ("Azure DevOps accepted your sign-in but git did not. Check that your account can read this "
                    "repository, or let your git credential manager sign in, under Advanced.", None)
        return ("The host accepted the token but git did not. Check that the token has Code (Read & write), or let "
                "your git credential manager sign in, under Advanced.", None)
    return _NETWORK, None


def checks(conn: Connection, token: str, repos: Sequence[tuple[str, Path, Config]]) -> list[Check]:
    """`doctor`'s rows for `conn` and `token` against `repos`, the repositories the connection would serve: the token,
    then each project's scopes, then git for one HTTPS repository. A token that is not accepted ends the list after one
    request."""
    valid = doctor.ado_valid_row(conn, token)
    if valid.status != "ok":
        return [valid]
    if not repos:
        return [valid, Check("ado scopes", "ok", "checked per repository by doctor")]
    rows = [valid]
    for project, members in _by_project(repos):
        rows += _scope_rows(conn, token, project, members)
    https = next((repo for _, repo, cfg in repos if _takes_a_token(repo, cfg)), None)
    if https is None:
        rows.append(Check("ado git auth", "ok", "not tried: no repository uses https"))
    else:
        rows.append(doctor_azure.ado_git_row(conn, token, https))
    return rows


def _by_project(repos: Sequence[tuple[str, Path, Config]]) -> list[tuple[str, list[tuple[Path, Config]]]]:
    """The repositories of each project they use (names compared without case), at most `PROJECTS_MAX`, by name."""
    found: dict[str, tuple[str, list[tuple[Path, Config]]]] = {}
    for _, repo, cfg in repos:
        project = integrations_run.boards_project(repo, cfg)
        found.setdefault(project.casefold(), (project, []))[1].append((repo, cfg))
    return [found[key] for key in sorted(found)[:PROJECTS_MAX]]


def _scope_rows(conn: Connection, token: str, project: str, members: list[tuple[Path, Config]]) -> list[Check]:
    needed = {scope for _, cfg in members for scope in doctor.ado_needed_scopes(cfg.hosts)}
    remotes = (_azure_remote(repo) for repo, cfg in members if cfg.hosts.forge == "azure_repos")
    name = next((remote.repo for remote in remotes if remote is not None), None)  # what Code reads
    at = replace(conn, project=project or conn.project)
    rows = doctor.ado_scope_rows(at, token, [scope for scope in doctor.SCOPES if scope in needed], name)
    return [row if row.status == "ok" else _ProjectCheck(row.name, row.status, row.detail, row.fix, at.project or "")
            for row in rows]


def _azure_remote(repo: Path) -> forge.Remote | None:
    remote = forge.Remote.parse(integrations_run._origin_url(repo))
    return remote if remote is not None and remote.host == forge.AZURE_REPOS else None


def _takes_a_token(repo: Path, cfg: Config) -> bool:
    """Whether `repo` is on Azure Repos with an HTTPS `origin`: an SSH one takes no token."""
    if cfg.hosts.forge != "azure_repos" or _azure_remote(repo) is None:
        return False
    return urllib.parse.urlsplit(integrations_run._origin_url(repo)).scheme.lower() == "https"
