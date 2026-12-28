"""GitLab for Connect and Check again (issue-284, section 2): one function gives the check rows of both, so the two
can't disagree. A row is `doctor_gitlab`'s, with `doctor`'s fix; a check that couldn't be done is already `fail`.
`GitLabAdapter` is what `host_connect` asks of both GitLab kinds, and puts Connect's own fix in `doctor`'s place.

It is imported only for a GitLab request."""

from __future__ import annotations

import functools
import urllib.parse
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import (doctor_gitlab, forge, ghe_checks, gitlab_auth, host_connect, host_setup, integrations,
                       integrations_gitlab, integrations_run, integrations_view, layers)
from agentflow.config_validate_rules import _keychain_problem
from agentflow.doctor import Check
from agentflow.host_connect import Refused
from agentflow.integrations_view import BadRequest

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.integrations_gitlab import GitLabConnection

ADDRESS_REFUSED = "that is not a GitLab hostname and path"
GHE_HOST_REFUSED = "a GitHub Enterprise connection already uses that host; remove it first"
TOKEN_REFUSED = "token must be 1 to 512 letters, digits, _, - and . and must not start with -"
CHECK_PROJECT_REFUSED = "check_project must be one of the organizations or a path under one"

_TOKEN_PAGE = "open_token_page"
_NEW_TOKEN = "Make a new token and paste it here."
_NO_API = "Make a token with the `api` scope and paste it here."
_WAIT = "GitLab didn't answer. Nothing was saved. Press Connect again."
_OLD_SERVER = "Upgrade GitLab to {}.{} or newer, or write the connection by hand (playbook §21)."
# the `detail`s of `doctor_gitlab`'s rows that no error kind names
_DEAD_TOKEN = ("the token is revoked", "the token is not active")
_NO_DESCRIPTION = "this GitLab server can't describe a token"
_NO_SCOPE = "the token is missing the `api` scope"
_LOW_ROLE = ("the role is lower than Developer", "the token's user is not a member of the project")
_DISABLED = ("merge requests are disabled", "issues are disabled")
_GIT_AUTHS = ("token", "credential_manager")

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


# --------------------------------------------------------------------------- Connect


def _connect_fix(row: Check, path: str, hostname: str) -> tuple[str, str | None]:
    """`(fix, action)` of a failed row as the Connect form words it (section 2's table): `doctor`'s fix speaks of a
    saved connection. A failure the table doesn't name keeps it."""
    if row.name == "gitlab git auth":
        return ghe_checks.connect_fix("ghe git auth", row.detail, hostname, path)[0], None
    kind = doctor_gitlab.error_kind(row)
    if kind == "tls":
        return doctor_gitlab._tls_fix(), None
    if kind in ("network", "throttled", "server"):
        return _WAIT, None
    if row.name == "gitlab token valid":
        if kind == "auth" or row.detail in _DEAD_TOKEN:
            return _NEW_TOKEN, _TOKEN_PAGE
        if row.detail == _NO_DESCRIPTION:
            return _OLD_SERVER.format(*doctor_gitlab.OLDEST_VERSION), None
    if row.name == "gitlab scopes" and row.detail == _NO_SCOPE:
        return _NO_API, _TOKEN_PAGE
    if row.name == "gitlab project":
        project, _, said = row.detail.partition(": ")
        if kind == "not_found":
            return (f"This token can't see `{project}`. Use a token that covers it, or choose a path that leaves it "
                    "out."), _TOKEN_PAGE
        if said in _LOW_ROLE:
            return f"Give the token the Developer role in `{project}`, or choose a path that leaves it out.", None
        if said in _DISABLED:
            return f"Turn them on in `{project}`'s settings, or choose a path that leaves it out.", None
    return row.fix, None


def _connect_row(path: str, row: Check, hostname: str) -> dict:
    """A `CheckRow` of `path`: a failed one carries Connect's own fix and button."""
    if row.status != "fail":
        return host_connect._row(path, row)
    fix, action = _connect_fix(row, path, hostname)
    return host_connect._row(path, replace(row, fix=fix), action)


def _held(conn: GitLabConnection) -> str | None:
    """The token `conn`'s place holds now, None for none; `GitLabAuthError` when it cannot be read, because then it
    could not be put back."""
    gitlab_auth.drop_cached(conn)
    try:
        return gitlab_auth.token(conn)
    except gitlab_auth.GitLabAuthError as exc:
        if exc.kind not in host_connect._NONE_HELD:
            raise
    return None


def _no_keychain(conn: GitLabConnection) -> dict | None:
    """The `gitlab token store` row when this machine can't use the keychain `conn` names, else None. It is given before
    the preview, which validates the candidate user file and would refuse that source with an error and no button."""
    if conn.token != "keychain" or not _keychain_problem("env:NAME or file"):
        return None
    return host_connect.not_stored("gitlab", conn.path, conn.token, gitlab_auth._error("no_tool", conn)).row()


class GitLabAdapter:
    """Both GitLab kinds: one token for every path of one host. A warning does not stop Connect; a successful answer
    carries the warnings as `notes`."""

    passing = ("ok", "warn")
    notes = True

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._listed: list = []  # the user file's connections of this kind, as written
        self._check_project = ""  # asked for by the access check only; never saved
        self._scopes: list[str] | None = None  # of the one token
        self._stored: list[GitLabConnection] = []

    def _entry(self, hostname: str, path: str) -> dict:
        """A new entry of the user file, without its token: `hostname` comes first, and only for Enterprise."""
        return {"hostname": hostname, "path": path} if self.kind == "gitlab_enterprise" else {"path": path}

    def _parse(self, entries: list) -> tuple[list[GitLabConnection], list[tuple[str, str]]]:
        return integrations_gitlab.parse_connections(self.kind, entries)

    def targets(self, body: dict) -> list[GitLabConnection]:
        if "project" in body:
            raise BadRequest(host_connect.PROJECT_REFUSED)
        source = host_connect.token_source(
            body, ("token", "env"), host_connect.SIGN_IN_REFUSED,
            lambda text: gitlab_auth.TOKEN.fullmatch(text) is not None and not text.startswith("-"), TOKEN_REFUSED)
        if body["sign_in"] == "env" and gitlab_auth.SOURCE.fullmatch(source) is None:
            raise BadRequest(host_connect.ENV_NAME_REFUSED)
        git_auth = body.get("git_auth", "token")
        if git_auth not in _GIT_AUTHS:
            raise BadRequest(host_connect.GIT_AUTH_REFUSED)
        hostname, names = body["hostname"], body["organizations"]
        if self.kind == "gitlab" and hostname != integrations_gitlab.GITLAB_COM:
            raise BadRequest(ADDRESS_REFUSED)
        asked = {"token": source, "git_auth": git_auth}
        conns, errors = self._parse([{**self._entry(hostname, name), **asked} for name in names])
        if errors or len(conns) != len(names):
            raise BadRequest(ADDRESS_REFUSED)
        if "check_project" in body:
            self._check_project = body["check_project"]
            found, errors = self._parse([{**self._entry(hostname, self._check_project), **asked}])
            if errors or not any(_under(found[0].path, conn.path) for conn in conns):
                raise BadRequest(CHECK_PROJECT_REFUSED)
        try:
            settings = layers.load_user_settings()
        except layers.LayerError:
            return conns  # `connect` refuses that file itself
        listed = getattr(settings, self.kind).get("connections")
        self._listed = listed if isinstance(listed, list) else []
        if self.kind == "gitlab_enterprise":
            ghe, _ = integrations.parse_ghe_connections(settings.github_enterprise.get("connections"))
            if integrations_gitlab.shared_hostnames(ghe, conns):
                raise BadRequest(GHE_HOST_REFUSED)
        return conns

    def token(self, body: dict, conn: GitLabConnection) -> str:
        if "token" in body:
            return body["token"]
        try:
            return gitlab_auth.token(conn)  # pressing Connect is what allows this read with the switch still off
        except gitlab_auth.GitLabAuthError as exc:
            raise Refused("gitlab token", str(exc), exc.fix) from None

    def _entries(self, listed: list, conns: list[GitLabConnection]) -> tuple[list, list[GitLabConnection]]:
        """The whole `connections` list to write, and the connections that named another token place before. An entry
        with the same hostname and path is updated in place and keeps its spelling; the others are appended; the rest
        stay as they are."""
        entries = list(listed)
        held = {(one.hostname, one.path): one for one in self._parse(listed)[0]}
        moved: list[GitLabConnection] = []
        for conn in conns:
            old = held.get((conn.hostname, conn.path))
            new = self._entry(conn.hostname, conn.path) if old is None else dict(entries[old.index])
            new["token"] = conn.token
            if conn.git_auth != "token" or "git_auth" in new:
                new["git_auth"] = conn.git_auth
            if old is None:
                entries.append(new)
                continue
            entries[old.index] = new
            if old.token != conn.token:
                moved.append(old)
        return entries, moved

    def _after(self, targets: list) -> tuple[list[GitLabConnection], list[GitLabConnection]]:
        """The connections as they will stand once saved, which decides who serves which repository, and those of
        `targets` among them."""
        found = {(one.hostname, one.path): one for one in self._parse(self._entries(self._listed, targets)[0])[0]}
        for position, conn in enumerate(targets):  # one past the parser's limit: the preview refuses the list
            found.setdefault((conn.hostname, conn.path), replace(conn, index=integrations.MAX_CONNECTIONS + position))
        return list(found.values()), [found[(conn.hostname, conn.path)] for conn in targets]

    def checks(self, targets: list, tokens: list[str], repos: host_connect.Repos) -> list[dict]:
        listed, wanted = self._after(targets)
        rows, self._scopes = check_rows(wanted, listed, tokens[0], repos, self._check_project)
        found = [_connect_row(path, row, wanted[0].hostname) for path, row in rows]
        if all(row["status"] in self.passing for row in found) and (refused := _no_keychain(targets[0])):
            found.append(refused)
        return found

    def before_save(self, targets: list) -> None:
        for conn in targets:  # before the preview: the rule for turning the switch on accepts this line
            integrations_view.append_log("gitlab_connection_tested", conn.path, host=conn.hostname, ok=True,
                                         scopes=self._scopes)

    def changes(self, listed: list, targets: list) -> list[dict]:
        return [{"key": [self.kind, "connections"], "value": self._entries(listed, targets)[0]},
                {"key": [self.kind, "enabled"], "value": True}]

    def swap(self, conn: GitLabConnection, token: str) -> Callable[[], None]:
        def put(value: str | None) -> None:
            if value is None:
                gitlab_auth.forget(conn)
            else:
                gitlab_auth.store(conn, value)

        undo = host_connect.swap_token(functools.partial(_held, conn), put, token,
                                       functools.partial(host_connect.not_stored, "gitlab", conn.path, conn.token))
        self._stored.append(conn)
        return undo

    def after_save(self, listed: list, targets: list) -> None:
        for conn in self._stored:
            integrations_view.append_log("gitlab_token_replaced", conn.path, host=conn.hostname, scopes=self._scopes)
        for old in self._entries(listed, targets)[1]:
            try:
                gitlab_auth.forget(old)
            except gitlab_auth.GitLabAuthError:
                pass  # the connection works; only the token at its earlier place is left behind

    def ready(self, targets: list, repos: host_connect.Repos) -> list[str]:
        listed, wanted = self._after(targets)
        served = _repositories(listed, repos)
        return sorted({one[0] for conn in wanted for one in served.get(conn.index, [])})

    def name(self, conn: GitLabConnection) -> str:
        return gitlab_auth.account(conn)
