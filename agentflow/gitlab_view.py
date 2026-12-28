"""Check again and Remove for a saved GitLab connection (issue-284, P2): `POST /api/user-config/gitlab/test` and
`gitlab/remove`. No answer or log line holds a token, and no refusal repeats a request value.

It reads and removes tokens, so it is imported only for a request to those two routes."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import gitlab_auth, integrations, integrations_gitlab, integrations_view, layers
from agentflow.doctor import Check

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.integrations_gitlab import GitLabConnection

_LABELS = {"gitlab": "GitLab", "gitlab_enterprise": "GitLab Enterprise"}
KIND_REFUSED = "kind must be gitlab or gitlab_enterprise"
REFUSED = "that is not a GitLab hostname and path"
OFF = "{} is off; press Connect to check the connection"
NOT_LISTED = "no {} connection in your user config has that hostname and path"
LAST = "Turn {} off first, or add another connection."

Send = Callable[[str, list], tuple[int, dict]]  # (base_sha256, changes) -> (status, body)
Repos = Sequence[tuple[str, Path, "Config"]]  # (name, checkout, merged config) of each repository of the workspace


def _requested(kind: str, hostname: str, path: str) -> GitLabConnection | None:
    """The hostname and path a request names, as the parser of `kind` reads them; None for any other. A `gitlab`
    connection names `gitlab.com` and no other host."""
    entry = {"path": path, "token": "keychain"}
    if kind == "gitlab_enterprise":
        entry["hostname"] = hostname
    elif hostname.lower() != integrations_gitlab.GITLAB_COM:
        return None
    found, _ = integrations_gitlab.parse_connections(kind, [entry])
    return found[0] if found else None


def _test(mine: GitLabConnection, valid: list[GitLabConnection], repos: Repos) -> tuple[int, dict]:
    """The check rows of `mine` with its stored token, and one log line. A token that can't be read is one row and no
    line."""
    from agentflow import connect_gitlab

    try:
        token = gitlab_auth.token(mine)
    except gitlab_auth.GitLabAuthError as exc:
        return 200, {"ok": False, "checks": [asdict(Check("gitlab token", "fail", str(exc), exc.fix))]}
    rows, scopes = connect_gitlab.check_rows([mine], valid, token, repos)
    ok = all(row.status != "fail" for _, row in rows)
    integrations_view.append_log("gitlab_connection_tested", mine.path, host=mine.hostname, ok=ok, scopes=scopes)
    return 200, {"ok": ok, "checks": [asdict(row) for _, row in rows]}


def _remove(base: str, mine: GitLabConnection, listed: list, enabled: bool, save: Send) -> tuple[int, dict]:
    """The entry leaves the user file through `save` (the dashboard's own user save: nothing is forgotten when it does
    not answer 200), then its stored token is forgotten. With the switch on, the last valid connection stays."""
    kept = [entry for index, entry in enumerate(listed) if index != mine.index]
    if enabled and not integrations_gitlab.parse_connections(mine.kind, kept)[0]:
        return 409, {"error": LAST.format(_LABELS[mine.kind])}
    status, answer = save(base, [{"key": [mine.kind, "connections"], "value": kept or None}])
    if status != 200:
        return status, answer
    try:
        forgotten, fix = gitlab_auth.forget(mine), ""
    except gitlab_auth.GitLabAuthError as exc:
        forgotten, fix = False, exc.fix
    answer = {**answer, "token_forgotten": forgotten}
    if fix:
        answer["error"] = fix
    elif forgotten:
        integrations_view.append_log("gitlab_token_removed", mine.path, host=mine.hostname)
    return 200, answer


def gitlab_post(route: str, raw: bytes, on: integrations.Switches, repos: Repos, save: Send) -> tuple[int, dict]:
    """The `test` or `remove` route, by `route`: the first refusal of P2's order that fits, else the answer. `on` holds
    the switches now."""
    named = {"kind": str, "hostname": str, "path": str}
    keys, required = {
        "test": (named, set(named)),
        "remove": ({"base_sha256": str, **named, "confirm": bool}, {"base_sha256", *named}),
    }[route]
    try:
        body = integrations_view.parse_body(raw, keys, required)
    except integrations_view.BadRequest as exc:
        return 400, {"error": str(exc)}
    if route == "remove" and body.get("confirm") is not True:
        return 400, {"error": integrations_view.NEEDS_CONFIRM}
    kind = body["kind"]
    if kind not in integrations.GITLAB_KINDS:
        return 400, {"error": KIND_REFUSED}
    wanted = _requested(kind, body["hostname"], body["path"])
    if wanted is None:
        return 400, {"error": REFUSED}
    enabled = getattr(on, kind)
    if route == "test" and not enabled:
        return 409, {"error": OFF.format(_LABELS[kind])}
    try:
        listed = getattr(layers.load_user_settings(), kind).get("connections")
    except layers.LayerError:
        return 400, {"error": integrations_view.USER_FILE_UNREADABLE}
    valid = integrations_gitlab.parse_connections(kind, listed)[0]
    # by equal hostname and path: `match_path` would take a group's connection for a path under it
    mine = next((one for one in valid if (one.hostname, one.path) == (wanted.hostname, wanted.path)), None)
    if mine is None:
        return 400, {"error": NOT_LISTED.format(_LABELS[kind])}
    if route == "test":
        return _test(mine, valid, repos)
    return _remove(body["base_sha256"], mine, listed, enabled, save)
