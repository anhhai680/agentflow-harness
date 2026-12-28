"""Connect a host in one step (connect-hosts H2 and H3, C3): check with the pasted token, store it, then write the user
file, taking back what was stored when the file is not written. What differs per host is its `Adapter`: GitHub
Enterprise's is here, Azure DevOps's in `connect_azure`, both GitLab kinds' in `connect_gitlab`.

`connect` takes the request's bytes and the dashboard's own preview and save of the user file. The token lives in the
call's variables only: it is in no reply, log line or change, and no error here is raised from one that could hold it."""

from __future__ import annotations

import functools
import threading
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

from agentflow import (doctor, doctor_ghe, forge, ghe_auth, ghe_checks, integrations, integrations_run,
                       integrations_view, layers, token_store)
from agentflow.config import Config
from agentflow.doctor import Check
from agentflow.forge import HostError
from agentflow.integrations import GheConnection
from agentflow.integrations_view import BadRequest

MAX_ORGANIZATIONS = 8
Send = Callable[[str, list], tuple[int, dict]]  # (base_sha256, changes) -> (status, body)
Repos = Sequence[tuple[str, Path, Config]]  # (name, checkout, merged config) of each repository of the workspace

KIND_REFUSED = "this version can't connect that kind of host"
CHECK_PROJECT_KIND_REFUSED = "check_project is for GitLab only"
ORGANIZATIONS_REFUSED = f"organizations must be 1 to {MAX_ORGANIZATIONS} different names"
SIGN_IN_REFUSED = "sign_in must be token or env"
AZ_CLI_REFUSED = "az_cli takes no token, env_name or store"
PROJECT_REFUSED = "project is for Azure DevOps only"
MIXED_REFUSED = "token and store go with sign_in token; env_name goes with sign_in env"
TOKEN_REFUSED = "token must be 1 to 255 letters, digits, _ and - and must not start with -"
ENV_NAME_REFUSED = "env_name must be a variable name: capitals, digits and _"
STORE_REFUSED = "store must be keychain or file"
GIT_AUTH_REFUSED = "git_auth must be token or credential_manager"
NOT_REMOVED = "the new token for {account} could not be removed: {fix}"
_KEYS = {"base_sha256": str, "kind": str, "hostname": str, "organizations": list, "sign_in": str, "token": str,
         "env_name": str, "store": str, "git_auth": str, "project": str, "check_project": str}
_REQUIRED = {"base_sha256", "kind", "hostname", "sign_in", "organizations"}
_GIT_AUTHS = ("token", "credential_manager")
_NONE_HELD = ("missing", "empty", "malformed")  # a place in one of these states holds no token worth putting back
_LOCK = threading.Lock()  # one save at a time: between the preview and the undo, nothing else here may write


class Refused(HostError):
    """A step of Connect that stops as one failed row of the form. Its text and `fix` never hold a token."""

    def __init__(self, name: str, detail: str, fix: str, organization: str = "", action: str | None = None) -> None:
        super().__init__(detail)
        self.name, self.fix, self.organization, self.action = name, fix, organization, action

    def row(self) -> dict:
        return _row(self.organization, Check(self.name, "fail", str(self), self.fix), self.action)


class NotStored(Refused):
    """A token that was not stored. `undo` is set when its place changed anyway, so it has to be put back."""

    def __init__(self, *row: Any, undo: Callable[[], None] | None = None) -> None:
        super().__init__(*row)
        self.undo = undo


class Adapter(Protocol):
    """What `connect` asks of a host. One serves one request, so it may remember what an earlier step found."""

    passing: tuple[str, ...]  # the statuses a check may have for the connection to be saved
    notes: bool  # whether a successful answer carries the `warn` rows

    def targets(self, body: dict) -> list[Any]: ...  # the connections as they would be saved; BadRequest

    def token(self, body: dict, conn: Any) -> str: ...  # pasted, or read from its source; Refused

    def checks(self, targets: list, tokens: list[str], repos: Repos) -> list[dict]: ...

    def before_save(self, targets: list) -> None: ...

    def changes(self, listed: object, targets: list) -> list[dict]: ...  # the list, then the switch

    def swap(self, conn: Any, token: str) -> Callable[[], None]: ...  # store, and give back the undo; NotStored

    def after_save(self, listed: object, targets: list) -> None: ...

    def ready(self, targets: list, repos: Repos) -> list[str]: ...

    def name(self, conn: Any) -> str: ...  # `hostname/organization`


def adapter(kind: str) -> Adapter | None:
    """The adapter of `kind`, None for a kind this version can't connect. Azure DevOps's and GitLab's modules are
    imported only for their own requests (D24)."""
    if kind in integrations.GITLAB_KINDS:
        from agentflow import connect_gitlab

        return connect_gitlab.GitLabAdapter(kind)
    if kind == integrations.GHE:
        return _Ghe()
    if kind == "azure_devops":
        from agentflow import connect_azure

        return connect_azure.AzureAdapter()
    return None


def connect(raw: bytes, preview: Send, save: Send, repos: Repos) -> tuple[int, dict]:
    """`POST /api/user-config/connect`: `(status, body)` as C3 gives them. Nothing is stored or saved unless every
    check passes, and a token stored before a save that does not answer 200 is taken back."""
    try:
        body, host, targets = _request(raw)
    except BadRequest as exc:
        return 400, {"error": str(exc)}
    try:
        listed = getattr(layers.load_user_settings(), body["kind"]).get("connections")
    except layers.LayerError:
        return 400, {"error": integrations_view.USER_FILE_UNREADABLE}
    if listed is not None and not isinstance(listed, list):  # writing a list over it would lose what it holds
        return 400, {"error": integrations_view.USER_FILE_UNREADABLE}
    try:
        tokens = [host.token(body, conn) for conn in targets]
    except Refused as refused:
        return 200, {"ok": False, "checks": [refused.row()]}
    rows = host.checks(targets, tokens, repos)
    if any(row["status"] not in host.passing for row in rows):
        return 200, {"ok": False, "checks": rows}
    with _LOCK:
        return _apply(body, host, targets, tokens, listed or [], rows, preview, save, repos)


def _request(raw: bytes) -> tuple[dict, Adapter, list]:
    """The body, its host's adapter and the connections it asks for, one per organization in its order; else
    `BadRequest` with a fixed text that repeats no value."""
    body = integrations_view.parse_body(raw, _KEYS, _REQUIRED)
    host = adapter(body["kind"])
    if host is None:
        raise BadRequest(KIND_REFUSED)
    names = body["organizations"]
    if not (1 <= len(names) <= MAX_ORGANIZATIONS and all(isinstance(name, str) for name in names)
            and len({name.lower() for name in names}) == len(names)):
        raise BadRequest(ORGANIZATIONS_REFUSED)
    if "check_project" in body and body["kind"] not in integrations.GITLAB_KINDS:
        raise BadRequest(CHECK_PROJECT_KIND_REFUSED)
    return body, host, host.targets(body)


def token_source(body: dict, sign_ins: tuple[str, ...], sign_in_refused: str, token_ok: Callable[[str], bool],
                 token_refused: str) -> str:
    """Where the request's connections take their token from: `keychain`, `file`, `env:NAME` or `az_cli`. The host
    says which sign-ins it has and what a pasted token looks like; NAME is checked by the host's parser."""
    sign_in = body["sign_in"]
    if sign_in not in sign_ins:
        raise BadRequest(sign_in_refused)
    if sign_in == integrations.AZ_CLI:
        if any(key in body for key in ("token", "env_name", "store")):
            raise BadRequest(AZ_CLI_REFUSED)
        return integrations.AZ_CLI
    unwanted = ("env_name",) if sign_in == "token" else ("token", "store")
    if any(key in body for key in unwanted):
        raise BadRequest(MIXED_REFUSED)
    wanted = "token" if sign_in == "token" else "env_name"
    if wanted not in body:
        raise BadRequest(f"{wanted} is required")
    if sign_in == "env":
        return f"env:{body['env_name']}"
    if not token_ok(body["token"]):
        raise BadRequest(token_refused)
    source = body.get("store", "keychain" if token_store.keychain_tool() else "file")
    if source not in ("keychain", "file"):
        raise BadRequest(STORE_REFUSED)
    return source


# --------------------------------------------------------------------------- store, save, undo


def swap_token(held: Callable[[], str | None], put: Callable[[str | None], None], token: str,
               refused: Callable[..., NotStored]) -> Callable[[], None]:
    """Store `token` in one place and give back the undo. `held` reads what the place holds (None for nothing) and
    `put` writes it (None empties it); both raise `HostError`. `refused(exc, undo=...)` is the failure to raise."""
    try:
        before = held()
    except HostError as exc:  # it could not be put back, so nothing is written
        raise refused(exc) from None
    undo = functools.partial(put, before)
    try:
        put(token)
    except HostError as exc:
        try:
            wrote = held() != before  # a store can fail after it wrote
        except HostError:
            wrote = True
        raise refused(exc, undo=undo if wrote else None) from None
    return undo


def not_stored(prefix: str, organization: str, source: str, exc: Any, undo: Callable[[], None] | None = None,
               ) -> NotStored:
    """The row of a token that `source` did not take; a keychain that refused offers the file instead."""
    action = "use_file" if source == "keychain" and exc.kind in ("no_tool", "tool_failed") else None
    return NotStored(f"{prefix} token store", str(exc), exc.fix, organization, action, undo=undo)


def _undo(host: Adapter, undos: list[tuple[Any, Callable[[], None]]]) -> list[str]:
    """Put back what each place held, or remove the token stored there; one line for each that failed."""
    failed: list[str] = []
    for conn, undo in reversed(undos):
        try:
            undo()
        except HostError as exc:
            failed.append(NOT_REMOVED.format(account=host.name(conn), fix=exc.fix))
    return failed


def _adding(answer: dict, failed: list[str]) -> dict:
    """`answer` with the undo failures added to its `error`."""
    if not failed:
        return answer
    return {**answer, "error": "; ".join(filter(None, [answer.get("error"), *failed]))}


def _apply(body: dict, host: Adapter, targets: list, tokens: list[str], listed: list, rows: list[dict], preview: Send,
           save: Send, repos: Repos) -> tuple[int, dict]:
    """The steps after the checks passed: preview the change, store the token, save, and on a save that does not answer
    200 take the token back."""
    host.before_save(targets)
    base = body["base_sha256"]
    changes = host.changes(listed, targets)
    status, proposal = preview(base, changes)
    if status != 200:
        return status, proposal
    error = next((issue["message"] for issue in proposal.get("issues", []) if issue["level"] == "error"), None)
    if error is not None:
        return 400, {"error": error}
    undos: list[tuple[Any, Callable[[], None]]] = []
    if body["sign_in"] == "token":
        for conn, secret in zip(targets, tokens):
            try:
                undos.append((conn, host.swap(conn, secret)))
            except NotStored as refusal:
                if refusal.undo is not None:
                    undos.append((conn, refusal.undo))
                return 200, _adding({"ok": False, "checks": [*rows, refusal.row()]}, _undo(host, undos))
    status, answer, failed = 0, {}, []
    try:
        status, answer = save(base, changes)
    finally:
        if status != 200:  # also when `save` raised
            failed = _undo(host, undos)
    if status != 200:
        return status, _adding(answer, failed)
    host.after_save(listed, targets)
    answer = {"ok": True, "connected": [host.name(conn) for conn in targets],
              "ready": host.ready(targets, repos), "diff": proposal["diff"]}
    if host.notes and (notes := [row for row in rows if row["status"] == "warn"]):
        answer["notes"] = notes
    return 200, answer


def _row(organization: str, check: Check, action: str | None = None) -> dict:
    """A `CheckRow`; `organization` is "" for a row about the host itself."""
    row = {"organization": organization, "name": check.name, "status": check.status, "detail": check.detail,
           "fix": check.fix}
    if action is not None:
        row["action"] = action
    return row


# --------------------------------------------------------------------------- GitHub Enterprise


class _Ghe:
    """GitHub Enterprise: one token for every organization of one host. A warning does not stop Connect."""

    passing = ("ok", "warn")
    notes = False

    def __init__(self) -> None:
        self._scopes: dict[str, list[str] | None] = {}  # what each organization passed
        self._stored: list[GheConnection] = []

    def targets(self, body: dict) -> list[GheConnection]:
        if "project" in body:
            raise BadRequest(PROJECT_REFUSED)
        source = token_source(body, ("token", "env"), SIGN_IN_REFUSED,
                              lambda text: ghe_auth.TOKEN.fullmatch(text) is not None and not text.startswith("-"),
                              TOKEN_REFUSED)
        if body["sign_in"] == "env" and ghe_auth.SOURCE.fullmatch(source) is None:
            raise BadRequest(ENV_NAME_REFUSED)
        git_auth = body.get("git_auth", "token")
        if git_auth not in _GIT_AUTHS:
            raise BadRequest(GIT_AUTH_REFUSED)
        names = body["organizations"]
        conns, errors = integrations.parse_ghe_connections(
            [{"hostname": body["hostname"], "organization": name, "token": source, "git_auth": git_auth}
             for name in names])
        if errors or len(conns) != len(names):
            raise BadRequest(integrations_view.GHE_REFUSED)
        return conns

    def token(self, body: dict, conn: GheConnection) -> str:
        if "token" in body:
            return body["token"]
        try:
            return ghe_auth.token(conn)  # pressing Connect is what allows this read with the switch still off
        except ghe_auth.GhEnterpriseAuthError as exc:
            raise Refused("ghe token", str(exc), exc.fix) from None

    def checks(self, targets: list, tokens: list[str], repos: Repos) -> list[dict]:
        rows, self._scopes = _check(targets, tokens[0], repos)
        return rows

    def before_save(self, targets: list) -> None:
        for conn in targets:  # before the preview: the rule for turning the switch on accepts this line
            integrations_view.append_log("ghe_connection_tested", conn.organization, host=conn.hostname, ok=True,
                                         scopes=self._scopes[conn.organization])

    def changes(self, listed: list, targets: list) -> list[dict]:
        return [{"key": ["github_enterprise", "connections"], "value": _entries(listed, targets)[0]},
                {"key": ["github_enterprise", "enabled"], "value": True}]

    def swap(self, conn: GheConnection, token: str) -> Callable[[], None]:
        def put(value: str | None) -> None:
            if value is None:
                ghe_auth.forget(conn, [])
            else:
                ghe_auth.store(conn, value)

        undo = swap_token(functools.partial(_held, conn), put, token,
                          functools.partial(not_stored, "ghe", conn.organization, conn.token))
        self._stored.append(conn)
        return undo

    def after_save(self, listed: list, targets: list) -> None:
        for conn in self._stored:
            integrations_view.append_log("ghe_token_replaced", conn.organization, host=conn.hostname,
                                         scopes=self._scopes[conn.organization])
        entries, moved = _entries(listed, targets)
        remaining, _ = integrations.parse_ghe_connections(entries)
        for old in moved:
            try:
                ghe_auth.forget(old, remaining)
            except ghe_auth.GhEnterpriseAuthError:
                pass  # the connection works; only the token at its earlier place is left behind

    def ready(self, targets: list, repos: Repos) -> list[str]:
        return _ready(targets, repos)

    def name(self, conn: GheConnection) -> str:
        return ghe_auth.account(conn)


def _checked_row(organization: str, check: Check, conn: GheConnection) -> dict:
    """A doctor row as the form shows it: a failed one carries Connect's own fix and button."""
    if check.status != "fail":
        return _row(organization, check)
    fix, action = ghe_checks.connect_fix(check.name, check.detail, conn.hostname, conn.organization)
    return _row(organization, replace(check, fix=fix), action)


def _origin_on(conn: GheConnection, repo: Path) -> str | None:
    """`repo`'s `origin` URL when it is on `conn`'s host and organization, else None."""
    url = integrations_run._origin_url(repo)
    remote = forge.Remote.parse(url, frozenset({conn.hostname}))
    if remote is None or remote.host != forge.GITHUB_ENTERPRISE:
        return None
    return url if (remote.hostname, remote.owner.lower()) == (conn.hostname, conn.organization) else None


def _preferred(repos: list[Path]) -> Path | None:
    """The first repository whose base commit has workflows, else the first: only one with workflows shows that the
    `workflow` scope is missing."""
    return next((repo for repo in repos if doctor._needs_workflow_scope(repo)), repos[0] if repos else None)


def _checked_repos(conn: GheConnection, repos: Repos) -> tuple[Path | None, Path | None]:
    """The repositories an organization is checked against: for the scopes any of its repositories, for git only one
    with an HTTPS origin, because an SSH origin takes no token."""
    found = [(repo, url) for _, repo, _ in repos if (url := _origin_on(conn, repo))]
    https = [repo for repo, url in found if urllib.parse.urlsplit(url).scheme.lower() == "https"]
    return _preferred([repo for repo, _ in found]), _preferred(https)


def _check(conns: list[GheConnection], secret: str, repos: Repos) -> tuple[list[dict], dict[str, list[str] | None]]:
    """Every check row, and the scopes each organization passed. A token the host does not accept ends the list after
    one request; otherwise every organization is checked, so one answer names every problem."""
    first = conns[0]
    valid = doctor.ghe_valid_row(first, secret)
    rows = [_checked_row("", valid, first)]
    scopes: dict[str, list[str] | None] = {}
    if valid.status == "fail":
        return rows, scopes
    version = doctor.ghe_version_row(first, secret)
    if version is not None:
        rows.append(_row("", version))
    for conn in conns:
        scope_repo, git_repo = _checked_repos(conn, repos)
        seen = doctor.ghe_org_row(conn, secret)
        scope_rows = doctor.ghe_scope_rows(conn, secret, scope_repo)
        if git_repo is None:
            git = Check("ghe git auth", "warn",
                        f"not tried: no repository of {conn.organization} has an HTTPS origin")
        else:
            git = doctor_ghe.connect_git_row(git_repo, conn, secret)
        rows += [_checked_row(conn.organization, check, conn) for check in (seen, *scope_rows, git)]
        scopes[conn.organization] = integrations_view._ghe_scopes_seen(scope_rows)
    return rows, scopes


def _entries(listed: list, conns: list[GheConnection]) -> tuple[list, list[GheConnection]]:
    """The whole `connections` list to write, and the connections that named another token place before. An entry that
    matches is updated in place, keeping its names as written; the others are appended; the rest stay as they are."""
    entries = list(listed)
    held, _ = integrations.parse_ghe_connections(listed)
    moved: list[GheConnection] = []
    for conn in conns:
        old = integrations.match_ghe(held, conn.hostname, conn.organization)
        new = {"hostname": conn.hostname, "organization": conn.organization} if old is None else dict(entries[old.index])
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


def _held(conn: GheConnection) -> str | None:
    """The token `conn`'s place holds now, None for none; `GhEnterpriseAuthError` when it cannot be read, because then
    it could not be put back."""
    ghe_auth.drop_cached(conn)
    try:
        return ghe_auth.token(conn)
    except ghe_auth.GhEnterpriseAuthError as exc:
        if exc.kind not in _NONE_HELD:
            raise
    return None


def _ready(conns: list[GheConnection], repos: Repos) -> list[str]:
    """The sorted names of the repositories the connections serve: `origin` is on a connected pair and the merged
    `forge.host` does not pin another host."""
    return sorted({name for name, repo, cfg in repos
                   if not integrations_view.pinned_elsewhere(cfg) and any(_origin_on(conn, repo) for conn in conns)})
