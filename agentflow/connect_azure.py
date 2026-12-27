"""Azure DevOps's side of Connect (connect-hosts H3): `doctor`'s own checks on a connection that is not saved yet, what
the form says about each one that failed, and `host_connect`'s adapter for the host.

An actor module, imported only for an Azure DevOps request. A token lives in the call's variables only, and no error here
is raised from one that could hold it.
"""

from __future__ import annotations

import functools
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from agentflow import (ado_auth, ado_http, doctor, doctor_azure, forge, host_connect, integrations, integrations_run,
                       integrations_view, layers)
from agentflow.config import Config
from agentflow.doctor import Check
from agentflow.integrations import Connection
from agentflow.integrations_view import BadRequest

PROJECTS_MAX = 8  # the most projects one request probes

_POLICY_DETAIL = "an organization or tenant policy refused the token"  # `doctor`'s words for a policy refusal
_CERTIFICATE = ("Ask IT for the company's CA certificate and add it to the system trust store. agentflow never skips "
                "this check.")
_NETWORK = "Check your network, VPN and proxy, then press Connect again."
_TOKEN_PAGE = "open_token_page"

SIGN_IN_REFUSED = "sign_in must be token, env or az_cli"
TOKEN_REFUSED = "token must be 20 to 256 letters and digits"
GIT_AUTH_REFUSED = "git_auth must be pat or credential_manager"
ENV_NAME_REFUSED = "env_name must be a variable name: capitals, digits and _"
ADDRESS_REFUSED = "that is not an Azure DevOps hostname, organization and project"
SEVERAL_REFUSED = "several organizations go with dev.azure.com and no project"
_HOST = "dev.azure.com"
_STORED = ("keychain", "file")  # the sources that keep a token agentflow wrote
_CANT_KEEP = "The token stored now can't be kept safe. Remove the connection first."
_OTHER_HOST = "Change origin of these repositories to that address, or remove that connection first."
_CONNECTIONS = ["azure_devops", "connections"]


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
        if detail.startswith(doctor_azure.NOT_RUN):
            return ("Remove it from that repository's git config, or set it in your own global git config, then press "
                    "Connect again.", None)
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
    https = [repo for _, repo, cfg in repos if _takes_a_token(repo, cfg)]
    reached = next((repo for repo in https if not _out_of_reach(conn, repo)), None)
    if reached is None:
        where = f" on {urllib.parse.urlsplit(conn.origin).hostname}" if https else ""
        rows.append(Check("ado git auth", "ok", f"not tried: no repository uses https{where}"))
    else:
        rows.append(doctor_azure.ado_git_row(conn, token, reached))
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


def _out_of_reach(conn: Connection, repo: Path) -> bool:
    """Whether `git` cannot use `conn`'s token for `repo`: the header goes to the connection's own host only, and
    `repo` has an HTTPS Azure Repos `origin` on the organization's other one. A credential manager has no such limit."""
    if conn.git_auth != "pat" or _azure_remote(repo) is None:
        return False
    origin = urllib.parse.urlsplit(integrations_run._origin_url(repo))
    return origin.scheme.lower() == "https" and origin.hostname != urllib.parse.urlsplit(conn.origin).hostname


# --------------------------------------------------------------------------- the adapter


@dataclass(frozen=True)
class _Target(Connection):
    """A connection as it would be saved, with the address as the request spelt it."""

    url: str = ""


def _identity(conn: Connection) -> tuple[str, str | None]:
    return integrations_view._identity(conn)


def _parsed(listed: object) -> list[Connection]:
    return integrations.parse_connections(listed or [])[0]


def _same(conns: Sequence[Connection], wanted: Connection) -> Connection | None:
    return next((conn for conn in conns if _identity(conn) == _identity(wanted)), None)


def _entries(listed: list, targets: Sequence[_Target]) -> list:
    """The whole `connections` list to write: an entry with a target's organization and project is updated in place and
    keeps its `url`, any other target is appended, and the rest stay as written."""
    entries = list(listed)
    held = _parsed(listed)
    for target in targets:
        old = _same(held, target)
        new = {"url": target.url} if old is None else dict(entries[old.index])
        new.update(token=target.token, git_auth=target.git_auth)
        if old is None:
            entries.append(new)
        else:
            entries[old.index] = new
    return entries


def _serving(conns: Sequence[Connection], repo: Path, cfg: Config) -> Connection | None:
    """The connection of `conns` that would serve `repo`, as `integrations_run.connection_for` picks one from the user
    file."""
    if "azure_devops" not in integrations.needs(cfg.hosts):
        return None
    try:
        if cfg.hosts.forge == "azure_repos":
            remote = _azure_remote(repo)
            return None if remote is None else integrations.match(conns, remote.org, remote.project or None)
        project = integrations_run.boards_project(repo, cfg)
        return integrations.match_project(conns, project) if project else None
    except integrations.Tie:
        return None


def _repos_of(target: Connection, conns: Sequence[Connection], repos: host_connect.Repos) -> list:
    """The repositories to check `target`'s token against: those the new list `conns` gives it, and those of the
    organization's other connections that read the same stored token."""
    reads = {conn.index for conn in conns if conn.org == target.org and (
        _identity(conn) == _identity(target) or (target.token in _STORED and conn.token == target.token))}
    served = [(name, repo, cfg, _serving(conns, repo, cfg)) for name, repo, cfg in repos]
    return [(name, repo, cfg) for name, repo, cfg, conn in served if conn is not None and conn.index in reads]


def _form_rows(found: list[tuple[Connection, list[Check]]]) -> list[dict]:
    """Each check as the form shows it: one that is not ok carries Connect's own fix and button."""
    accepted = {conn.org for conn, rows in found
                if any(row.name == "ado token valid" and row.status == "ok" for row in rows)}
    shown: list[dict] = []
    for conn, rows in found:
        for row in rows:
            action = None
            if row.status != "ok" and row.name != "ado connection":  # that one already says what to do
                fix, action = connect_fix(row, conn, others_ok=bool(accepted - {conn.org}))
                row = replace(row, fix=fix)
            shown.append(host_connect._row(conn.org, row, action))
    return shown


class AzureAdapter:
    """Azure DevOps: one pasted token, variable or Azure CLI sign-in for every organization. Any check that is not ok,
    a warning too, stops Connect."""

    passing = ("ok",)
    notes = False

    def __init__(self) -> None:
        self._scopes: dict[str, list[str] | None] = {}  # what each organization passed; None when none was probed
        self._stored: set[str] = set()
        self._signed_in = False

    def targets(self, body: dict) -> list[_Target]:
        source = host_connect.token_source(body, ("token", "env", integrations.AZ_CLI), SIGN_IN_REFUSED,
                                           lambda text: integrations_view.PAT_SHAPE.fullmatch(text) is not None,
                                           TOKEN_REFUSED)
        git_auth = body.get("git_auth", "pat")
        if git_auth not in ("pat", "credential_manager"):
            raise BadRequest(GIT_AUTH_REFUSED)
        names, project = body["organizations"], body.get("project")
        host = body["hostname"].lower() if body["hostname"].isascii() else ""
        if len(names) > 1 and (project is not None or host.endswith(".visualstudio.com")):
            raise BadRequest(SEVERAL_REFUSED)
        if host not in (_HOST, f"{names[0].lower()}.visualstudio.com"):
            raise BadRequest(ADDRESS_REFUSED)
        try:
            path = "" if project is None else "/" + urllib.parse.quote(project, safe="")
        except UnicodeError:  # a lone surrogate
            raise BadRequest(ADDRESS_REFUSED) from None
        urls = [f"https://{host}/{name}{path}" if host == _HOST else f"https://{host}{path}" for name in names]
        conns, errors = integrations.parse_connections(
            [{"url": url, "token": source, "git_auth": git_auth} for url in urls])
        if any(at.endswith(".token") for at, _ in errors):
            raise BadRequest(ENV_NAME_REFUSED)
        # the parser reads an address: a name with a slash in it would pass as another organization or project
        if errors or [(conn.org, conn.project) for conn in conns] != [(name.lower(), project) for name in names]:
            raise BadRequest(ADDRESS_REFUSED)
        return [_Target(**vars(conn), url=url) for conn, url in zip(conns, urls)]

    def token(self, body: dict, conn: Connection) -> str:
        if "token" in body:
            return body["token"]
        if conn.token == integrations.AZ_CLI:
            self._sign_in(conn)
            ado_auth.forget(conn, [])  # only the kept Entra token: an `az login` since the last press has to count
        try:
            return ado_auth.token(conn)  # pressing Connect is what allows this read with the switch still off
        except ado_auth.AdoAuthError as exc:
            raise host_connect.Refused("ado token", str(exc), exc.fix) from None

    def _sign_in(self, conn: Connection) -> None:
        """Once per request: `Refused` when `az` is not there or is not signed in."""
        if self._signed_in:
            return
        try:
            self._signed_in = ado_auth.az_signed_in(conn)
        except ado_auth.AdoAuthError as exc:
            raise host_connect.Refused("ado az", "az is not on PATH", exc.fix) from None
        if not self._signed_in:
            raise host_connect.Refused("ado az", "az is not signed in", ado_auth._fix("az_failed", conn))

    def checks(self, targets: list, tokens: list[str], repos: host_connect.Repos) -> list[dict]:
        try:
            listed = layers.load_user_settings().azure_devops.get("connections")
        except layers.LayerError:  # it changed since `connect` read it: the save refuses that
            listed = None
        listed = listed if isinstance(listed, list) else []
        held, new = _parsed(listed), _parsed(_entries(listed, targets))
        found: list[tuple[Connection, list[Check]]] = []
        for target, token in zip(targets, tokens):
            old = _same(held, target)
            if old is not None and old.origin != target.origin:  # its `url` would stay, and git's header with it
                rows = [Check("ado connection", "fail",
                              f"{target.org} is already connected as {urllib.parse.urlsplit(old.origin).hostname}",
                              _OTHER_HOST)]
            else:
                rows = checks(target, token, _repos_of(target, new, repos))
            self._scopes[target.org] = [scope for scope in doctor.SCOPES
                                        if any(row.detail == f"{scope} scope ok" for row in rows)] or None
            found.append((target, rows))
        return _form_rows(found)

    def before_save(self, targets: list) -> None:
        """Nothing: turning the Azure DevOps switch on asks for no earlier log line."""

    def changes(self, listed: list, targets: list) -> list[dict]:
        return [{"key": _CONNECTIONS, "value": _entries(listed, targets)},
                {"key": ["azure_devops", "enabled"], "value": True}]

    def swap(self, conn: Connection, token: str) -> Callable[[], None]:
        def held() -> str | None:
            try:
                found = ado_auth.token(conn)
            except ado_auth.AdoAuthError as exc:
                if exc.kind in ("missing", "empty"):
                    return None
                raise
            if integrations_view.PAT_SHAPE.fullmatch(found) is None:  # `store` would refuse to put it back
                raise ado_auth.AdoAuthError("unsafe", "Remove the connection, then press Connect again.", _CANT_KEEP)
            return found

        def put(value: str | None) -> None:
            if value is None:
                ado_auth.forget(conn, [])
            else:
                ado_auth.store(conn, value)

        undo = host_connect.swap_token(held, put, token,
                                       functools.partial(host_connect.not_stored, "ado", conn.org, conn.token))
        self._stored.add(conn.org)
        return undo

    def after_save(self, listed: list, targets: list) -> None:
        for conn in targets:
            scopes = self._scopes[conn.org]  # a save means every row is ok, so what passed is what was probed
            if conn.org in self._stored:
                integrations_view.append_log("ado_token_replaced", conn.org, scopes=scopes, probed=scopes)
            else:
                integrations_view.append_log("ado_connection_tested", conn.org, ok=True, scopes=scopes, probed=scopes)
        held, remaining = _parsed(listed), _parsed(_entries(listed, targets))
        for target in targets:
            old = _same(held, target)
            if old is None or old.token == target.token:
                continue
            try:
                ado_auth.forget(old, remaining)
            except ado_auth.AdoAuthError:
                pass  # the connection works; only the token at its earlier place is left behind

    def ready(self, targets: list, repos: host_connect.Repos) -> list[str]:
        """The sorted names of the repositories a connected organization now serves, git included, and nothing
        parks."""
        wanted = {_identity(conn) for conn in targets}
        found: set[str] = set()
        for name, repo, cfg in repos:
            try:
                conn = integrations_run.connection_for(repo, cfg)
                if conn is None or _identity(conn) not in wanted or integrations_run.parked(cfg, repo) is not None:
                    continue
                if cfg.hosts.forge != "azure_repos" or not _out_of_reach(conn, repo):  # Boards only: git is elsewhere
                    found.add(name)
            except (layers.LayerError, OSError, ValueError):
                continue
        return sorted(found)

    def name(self, conn: Connection) -> str:
        return f"{urllib.parse.urlsplit(conn.origin).hostname}/{conn.org}"
