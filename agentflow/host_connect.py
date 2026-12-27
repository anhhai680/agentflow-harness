"""Connect a host in one step (connect-hosts H2, C3): check with the pasted token, store it, then write the user file,
taking back what was stored when the file is not written. H2 connects GitHub Enterprise.

`connect` takes the request's bytes and the dashboard's own preview and save of the user file. The token lives in the
call's variables only: it is in no reply, log line or change, and no error here is raised from one that could hold it."""

from __future__ import annotations

import threading
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from types import ModuleType

from agentflow import (doctor, doctor_ghe, forge, ghe_auth, ghe_checks, integrations, integrations_run,
                       integrations_view, layers, token_store)
from agentflow.config import Config
from agentflow.doctor import Check
from agentflow.integrations import GheConnection
from agentflow.integrations_view import BadRequest

MAX_ORGANIZATIONS = 8
Send = Callable[[str, list], tuple[int, dict]]  # (base_sha256, changes) -> (status, body)
Repos = Sequence[tuple[str, Path, Config]]  # (name, checkout, merged config) of each repository of the workspace

KIND_REFUSED = "this version connects GitHub Enterprise only"
ORGANIZATIONS_REFUSED = f"organizations must be 1 to {MAX_ORGANIZATIONS} different names"
SIGN_IN_REFUSED = "sign_in must be token or env"
MIXED_REFUSED = "token and store go with sign_in token; env_name goes with sign_in env"
TOKEN_REFUSED = "token must be 1 to 255 letters, digits, _ and - and must not start with -"
ENV_NAME_REFUSED = "env_name must be a variable name: capitals, digits and _"
STORE_REFUSED = "store must be keychain or file"
GIT_AUTH_REFUSED = "git_auth must be token or credential_manager"
NOT_REMOVED = "the new token for {account} could not be removed: {fix}"
_KEYS = {"base_sha256": str, "kind": str, "hostname": str, "organizations": list, "sign_in": str, "token": str,
         "env_name": str, "store": str, "git_auth": str}
_REQUIRED = {"base_sha256", "kind", "hostname", "sign_in", "organizations"}
_GIT_AUTHS = ("token", "credential_manager")
_NONE_HELD = ("missing", "empty", "malformed")  # a place in one of these states holds no token worth putting back
_LOCK = threading.Lock()  # one save at a time: between the preview and the undo, nothing else here may write


def connect(raw: bytes, preview: Send, save: Send, repos: Repos) -> tuple[int, dict]:
    """`POST /api/user-config/connect`: `(status, body)` as C3 gives them. Nothing is stored or saved unless every
    check passes, and a token stored before a save that does not answer 200 is taken back."""
    try:
        body, conns = _request(raw)
    except BadRequest as exc:
        return 400, {"error": str(exc)}
    try:
        listed = layers.load_user_settings().github_enterprise.get("connections")
    except layers.LayerError:
        return 400, {"error": integrations_view.USER_FILE_UNREADABLE}
    if listed is not None and not isinstance(listed, list):  # writing a list over it would lose what it holds
        return 400, {"error": integrations_view.USER_FILE_UNREADABLE}
    secret = body.get("token")
    if secret is None:
        refused = None
        try:
            secret = ghe_auth.token(conns[0])  # pressing Connect is what allows this read with the switch still off
        except ghe_auth.GhEnterpriseAuthError as exc:
            refused = Check("ghe token", "fail", str(exc), exc.fix)
        if refused is not None:
            return 200, {"ok": False, "checks": [_row("", refused)]}
    rows, scopes = _check(conns, secret, repos)
    if any(row["status"] == "fail" for row in rows):
        return 200, {"ok": False, "checks": rows}
    with _LOCK:
        return _apply(body, conns, listed or [], rows, scopes, preview, save, repos)


def _request(raw: bytes) -> tuple[dict, list[GheConnection]]:
    """The body and the connections it asks for, one per organization in its order; else `BadRequest` with a fixed
    text that repeats no value."""
    body = integrations_view.parse_body(raw, _KEYS, _REQUIRED)
    if body["kind"] != integrations.GHE:
        raise BadRequest(KIND_REFUSED)
    names = body["organizations"]
    if not (1 <= len(names) <= MAX_ORGANIZATIONS and all(isinstance(name, str) for name in names)
            and len({name.lower() for name in names}) == len(names)):
        raise BadRequest(ORGANIZATIONS_REFUSED)
    sign_in = body["sign_in"]
    if sign_in not in ("token", "env"):
        raise BadRequest(SIGN_IN_REFUSED)
    unwanted = ("env_name",) if sign_in == "token" else ("token", "store")
    if any(key in body for key in unwanted):
        raise BadRequest(MIXED_REFUSED)
    wanted = "token" if sign_in == "token" else "env_name"
    if wanted not in body:
        raise BadRequest(f"{wanted} is required")
    if sign_in == "token":
        if ghe_auth.TOKEN.fullmatch(body["token"]) is None or body["token"].startswith("-"):
            raise BadRequest(TOKEN_REFUSED)
        source = body.get("store", "keychain" if token_store.keychain_tool() else "file")
        if source not in ("keychain", "file"):
            raise BadRequest(STORE_REFUSED)
    else:
        source = f"env:{body['env_name']}"
        if ghe_auth.SOURCE.fullmatch(source) is None:
            raise BadRequest(ENV_NAME_REFUSED)
    git_auth = body.get("git_auth", "token")
    if git_auth not in _GIT_AUTHS:
        raise BadRequest(GIT_AUTH_REFUSED)
    conns, errors = integrations.parse_ghe_connections(
        [{"hostname": body["hostname"], "organization": name, "token": source, "git_auth": git_auth}
         for name in names])
    if errors or len(conns) != len(names):
        raise BadRequest(integrations_view.GHE_REFUSED)
    return body, conns


# --------------------------------------------------------------------------- the checks


def _azure() -> ModuleType:
    """Azure DevOps's checks, imported only for its own request (D24). `connect` takes no such request yet."""
    from agentflow import connect_azure

    return connect_azure


def _row(organization: str, check: Check, action: str | None = None) -> dict:
    """A `CheckRow`; `organization` is "" for a row about the host itself."""
    row = {"organization": organization, "name": check.name, "status": check.status, "detail": check.detail,
           "fix": check.fix}
    if action is not None:
        row["action"] = action
    return row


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


# --------------------------------------------------------------------------- store, save, undo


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


def _store(conns: list[GheConnection], secret: str, stored: list[tuple[GheConnection, str | None]],
           ) -> tuple[GheConnection, ghe_auth.GhEnterpriseAuthError] | None:
    """Store `secret` for each connection, adding each one written to `stored` with what its place held; the first
    connection that refuses and why, or None."""
    for conn in conns:
        try:
            held = _held(conn)
        except ghe_auth.GhEnterpriseAuthError as exc:
            return conn, exc
        try:
            ghe_auth.store(conn, secret)
        except ghe_auth.GhEnterpriseAuthError as exc:
            if _changed(conn, held):
                stored.append((conn, held))
            return conn, exc
        stored.append((conn, held))
    return None


def _changed(conn: GheConnection, held: str | None) -> bool:
    """Whether `conn`'s place no longer holds `held`, or cannot be read to say so: a store can fail after it wrote."""
    try:
        return _held(conn) != held
    except ghe_auth.GhEnterpriseAuthError:
        return True


def _undo(stored: list[tuple[GheConnection, str | None]]) -> list[str]:
    """Put back what each place held, or remove the token stored there; one line for each that failed."""
    failed: list[str] = []
    for conn, held in reversed(stored):
        try:
            if held is None:
                ghe_auth.forget(conn, [])
            else:
                ghe_auth.store(conn, held)
        except ghe_auth.GhEnterpriseAuthError as exc:
            failed.append(NOT_REMOVED.format(account=ghe_auth.account(conn), fix=exc.fix))
    return failed


def _adding(answer: dict, failed: list[str]) -> dict:
    """`answer` with the undo failures added to its `error`."""
    if not failed:
        return answer
    return {**answer, "error": "; ".join(filter(None, [answer.get("error"), *failed]))}


def _ready(conns: list[GheConnection], repos: Repos) -> list[str]:
    """The sorted names of the repositories the connections serve: `origin` is on a connected pair and the merged
    `forge.host` does not pin another host."""
    return sorted({name for name, repo, cfg in repos
                   if not integrations_view.pinned_elsewhere(cfg) and any(_origin_on(conn, repo) for conn in conns)})


def _apply(body: dict, conns: list[GheConnection], listed: list, rows: list[dict],
           scopes: dict[str, list[str] | None], preview: Send, save: Send, repos: Repos) -> tuple[int, dict]:
    """The steps after the checks passed: log them, preview the change, store the token, save, and on a save that does
    not answer 200 take the token back."""
    for conn in conns:  # before the preview: the rule for turning the switch on accepts this line
        integrations_view.append_log("ghe_connection_tested", conn.organization, host=conn.hostname, ok=True,
                                     scopes=scopes[conn.organization])
    base = body["base_sha256"]
    entries, moved = _entries(listed, conns)
    changes = [{"key": ["github_enterprise", "connections"], "value": entries},
               {"key": ["github_enterprise", "enabled"], "value": True}]
    status, proposal = preview(base, changes)
    if status != 200:
        return status, proposal
    error = next((issue["message"] for issue in proposal.get("issues", []) if issue["level"] == "error"), None)
    if error is not None:
        return 400, {"error": error}
    stored: list[tuple[GheConnection, str | None]] = []
    if body["sign_in"] == "token":
        refusal = _store(conns, body["token"], stored)
        if refusal is not None:
            conn, exc = refusal
            use_file = conn.token == "keychain" and exc.kind in ("no_tool", "tool_failed")
            row = _row(conn.organization, Check("ghe token store", "fail", str(exc), exc.fix),
                       "use_file" if use_file else None)
            return 200, _adding({"ok": False, "checks": [*rows, row]}, _undo(stored))
    status, answer, failed = 0, {}, []
    try:
        status, answer = save(base, changes)
    finally:
        if status != 200:  # also when `save` raised
            failed = _undo(stored)
    if status != 200:
        return status, _adding(answer, failed)
    for conn, _ in stored:
        integrations_view.append_log("ghe_token_replaced", conn.organization, host=conn.hostname,
                                     scopes=scopes[conn.organization])
    remaining, _ = integrations.parse_ghe_connections(entries)
    for old in moved:
        try:
            ghe_auth.forget(old, remaining)
        except ghe_auth.GhEnterpriseAuthError:
            pass  # the connection works; only the token at its earlier place is left behind
    return 200, {"ok": True, "connected": [ghe_auth.account(conn) for conn in conns],
                 "ready": _ready(conns, repos), "diff": proposal["diff"]}
