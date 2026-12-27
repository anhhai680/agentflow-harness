"""GitLab for Connect and Check again (issue-284, section 2): one function gives the check rows of both, so the two
can't disagree. A row is `doctor_gitlab`'s, with `doctor`'s fix; a check that couldn't be done is already `fail`.

It is imported only for a GitLab request."""

from __future__ import annotations

import urllib.parse
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import doctor_gitlab, forge, host_setup, integrations_run, integrations_view
from agentflow.doctor import Check

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.integrations_gitlab import GitLabConnection

PROJECTS_MAX = 10  # the most repositories one path is checked against
_SCOPE = "api"
_UNREACHED = ("network", "tls", "throttled")  # a host in such a state is not asked again for the next repository
_Served = tuple[str, Path, str, bool]  # a repository: its name, checkout, project path and "origin is HTTPS"


def _stops(row: Check) -> Check:
    """A check that couldn't be done is `fail`, as one that did not pass."""
    return replace(row, status="fail") if row.status == "warn" else row


def _under(project: str, path: str) -> bool:
    """Is `project` the path itself or something under it, ignoring case? `path` is lower-cased."""
    return f"{project.lower()}/".startswith(f"{path}/")


def _repositories(listed: Sequence[GitLabConnection],
                  repos: Sequence[tuple[str, Path, Config | None]]) -> dict[int, list[_Served]]:
    """By a connection's `index`, the repositories of `repos` it serves among `listed`, sorted by name. One that cannot
    be read, or whose `forge.host` pins another kind, is left out."""
    hosts = frozenset(conn.hostname for conn in listed)
    found: dict[int, list[_Served]] = {}
    for name, repo, cfg in repos:
        try:
            if cfg is None or not repo.is_dir() or integrations_view.pinned_elsewhere(cfg, listed[0].kind):
                continue
            url = integrations_run._origin_url(repo)
            remote = forge.Remote.parse(url, gitlab_hosts=hosts)
            served = host_setup.gitlab_served([host_setup.SetupRepo(name, remote, None, False, None)], listed)
            for index in served:
                https = urllib.parse.urlsplit(url).scheme.lower() == "https"
                found.setdefault(index, []).append((name, repo, f"{remote.owner}/{remote.name}", https))
        except Exception:  # a hostile pack or folder
            continue
    return {index: sorted(mine, key=lambda one: one[0]) for index, mine in found.items()}


def _project_rows(conn: GitLabConnection, token: str, served: list[_Served], description: dict | None,
                  check_project: str) -> Iterator[Check]:
    """The `gitlab project` rows of one path, each made only when asked for. With no repository the access is still
    checked: `check_project` when it lies under the path, else the path itself."""
    if not served:
        asked = check_project if _under(check_project, conn.path) else conn.path
        yield _stops(doctor_gitlab.path_row(conn, token, asked, description))
        return
    for _, _, project, _ in served[:PROJECTS_MAX]:
        row = _stops(doctor_gitlab.project_row(conn, token, project, description))
        yield replace(row, detail=f"{project}: {row.detail}")


def _git_row(conn: GitLabConnection, token: str, served: list[_Served]) -> Check:
    """`gitlab git auth` in the first repository with an HTTPS `origin`: an SSH one takes no token."""
    repo = next((repo for _, repo, _, https in served if https), None)
    if repo is None:
        return Check("gitlab git auth", "warn", f"not tried: no repository with an HTTPS origin under {conn.path}")
    return doctor_gitlab.connect_git_row(repo, conn, token)


def check_rows(conns: Sequence[GitLabConnection], listed: Sequence[GitLabConnection], token: str,
               repos: Sequence[tuple[str, Path, Config | None]],
               check_project: str = "") -> tuple[list[tuple[str, Check]], list[str] | None]:
    """`(path, row)` pairs of the connections `conns` with `token`, `""` for a row about the token or the server, and
    the scopes for the log: `["api"]`, `[]` (known to be missing) or None (not known). `conns` are members of `listed`,
    the whole list of their kind, which decides which repository belongs to which. A token that did not pass ends the
    list after one request, and so does a project that could not be reached."""
    first = conns[0]
    valid, description, kind = doctor_gitlab.valid_row(first, token)
    if kind is not None:
        valid = _stops(valid)
    rows = [("", valid)]
    if valid.status == "fail":
        return rows, None
    scoped = doctor_gitlab.scopes_row(first, description, kind)
    scopes = {"ok": [_SCOPE], "fail": []}.get(scoped.status)
    rows += [("", _stops(scoped)), ("", doctor_gitlab.version_row(first, token))]
    served = _repositories(listed, repos)
    for conn in conns:
        mine = served.get(conn.index, [])
        for row in _project_rows(conn, token, mine, description, check_project):
            rows.append((conn.path, row))
            if doctor_gitlab.error_kind(row) in _UNREACHED:
                return rows, scopes
        if len(mine) > PROJECTS_MAX:
            left = len(mine) - PROJECTS_MAX
            rows.append((conn.path, Check(
                "gitlab project", "warn",
                f"{conn.path}: not checked: {left} more (at most {PROJECTS_MAX} repositories per path)",
                "run `agentflow doctor` in each of them")))
        rows.append((conn.path, _git_row(conn, token, mine)))
    return rows, scopes
