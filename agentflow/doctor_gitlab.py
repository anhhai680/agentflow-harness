"""The doctor's GitLab rows (issue-279, C10). `doctor.run_checks` imports this module only for a repository whose pair
needs a GitLab switch."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import integrations, integrations_run, layers, token_store
from agentflow.config import Config
from agentflow.doctor import Check
from agentflow.doctor_integrations import gitlab_fix

if TYPE_CHECKING:
    from agentflow.gitlab_http import GitLabError
    from agentflow.integrations_gitlab import GitLabConnection

EXPIRY_WARN_DAYS = 7
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SELF = ["personal_access_tokens", "self"]


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _expiry(value: object) -> date | None:
    """GitLab's `expires_at`, or None for anything that is not a date: no other text of it is ever shown."""
    if not isinstance(value, str) or _DATE.fullmatch(value) is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _tls_fix() -> str:
    platform = token_store.platform_name()
    if platform == "win32":
        return "Add your company's CA to the Windows certificate store."
    fix = "Set SSL_CERT_FILE to a file that holds the public CAs and your company's CA."
    return fix + (" A CA in Keychain isn't seen." if platform == "darwin" else "")


def _error_fix(kind: str, conn: GitLabConnection) -> str:
    who = f"{conn.hostname}/{conn.path}"
    if kind == "tls":
        return _tls_fix()
    fixes = {
        "auth": f"replace the token of {who} with one that {conn.hostname} accepts",
        "scope": f"give the token of {who} the `api` scope",
        "forbidden": f"check the role of the token of {who} in GitLab",
        "not_found": f"check the path of {who} and that the token can see it",
        "network": f"check that {conn.hostname} can be reached from this machine, and the proxy settings",
        "moved": "update the repository's `origin`",
        "refused": f"check that {conn.hostname} is a GitLab server",
    }
    return fixes.get(kind, "run `agentflow doctor` again later")


def _problem_row(name: str, error: GitLabError, conn: GitLabConnection, warn: frozenset[str]) -> Check:
    """The row of a failed call: a warning for a kind in `warn`, else a failure. A refused token leaves the cache."""
    if error.kind == "auth":
        from agentflow import gitlab_auth

        gitlab_auth.drop_cached(conn)
    return Check(name, "warn" if error.kind in warn else "fail", error.message, _error_fix(error.kind, conn))


def _valid_row(conn: GitLabConnection, token: str) -> tuple[Check, dict | None, str | None]:
    """The `gitlab token valid` row, the token's description and the error's kind, so later rows ask nothing twice."""
    from agentflow import gitlab_http

    name = "gitlab token valid"
    try:
        reply = gitlab_http.get(conn, token, _SELF)
        if not isinstance(reply, dict):
            raise gitlab_http.GitLabError("refused")
    except gitlab_http.GitLabError as exc:
        if exc.kind == "scope":  # GitLab only names a missing scope for a token it accepts
            return Check(name, "ok", "the token is accepted"), None, exc.kind
        if exc.kind == "not_found":
            row = Check(name, "warn", "this GitLab server can't describe a token",
                        "nothing to change unless another `gitlab` row fails")
            return row, None, exc.kind
        return _problem_row(name, exc, conn, frozenset({"throttled", "server"})), None, exc.kind
    if reply.get("revoked") is True or reply.get("active") is False:
        state = "revoked" if reply.get("revoked") is True else "not active"
        return Check(name, "fail", f"the token is {state}", _error_fix("auth", conn)), reply, None
    expires = _expiry(reply.get("expires_at"))
    if expires is None:
        return Check(name, "ok", "the token is accepted"), reply, None
    detail = f"the token is accepted; it expires on {expires.isoformat()}"
    if (expires - _today()).days > EXPIRY_WARN_DAYS:
        return Check(name, "ok", detail), reply, None
    return Check(name, "warn", detail, f"replace the token of {conn.hostname}/{conn.path} before it expires"), reply, None


def gitlab_checks(cfg: Config, repo: Path, on: integrations.Switches) -> list[Check]:
    """The `gitlab` rows. A row that cannot go on ends the list."""
    name = "gitlab connection"
    host = cfg.hosts.forge  # a GitLab forge goes only with its own tracker, so it names the pair's switch
    if not getattr(on, host):
        line = integrations.PARKED_LINE[host]
        return [Check(name, "fail", line, gitlab_fix(host, line))]
    try:
        conn = integrations_run.gitlab_connection_for(repo, cfg)
    except layers.LayerError as exc:
        return [Check(name, "fail", f"could not read the user file: {exc}", "repair the user file")]
    if conn is None:
        line = integrations.NO_GITLAB_CONNECTION_LINE[host]
        return [Check(name, "fail", line, gitlab_fix(host, line))]
    rows = [Check(name, "ok", f"{conn.hostname}/{conn.path} ({host}.connections[{conn.index}])")]
    from agentflow import gitlab_auth

    try:
        token = gitlab_auth.token(conn)
    except gitlab_auth.GitLabAuthError as exc:
        return [*rows, Check("gitlab token", "fail", str(exc), exc.fix)]
    rows.append(Check("gitlab token", "ok", gitlab_auth.source_label(conn.token)))
    row, _description, _kind = _valid_row(conn, token)
    return [*rows, row]
