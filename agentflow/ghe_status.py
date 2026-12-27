"""What the dashboard shows of the GitHub Enterprise connections, and the rule for turning the switch on (E4, C7, C11).

Both are pure: the switch, the user file's connections and the lines of `integrations.log` go in, a JSON object or a
bool comes out. Nothing here reads a keychain or a token file, and no token, header or reply body is in what it
builds: a connection's `stored`, `checked_at` and `scopes` are the newest log line's facts about its (hostname,
organization) pair. The log is untrusted input (a file in the user's state folder), so a line is used only when its
`host` and `org` are strings that equal the pair, and a value of another shape is left out.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from agentflow import ghe_auth, host_setup, integrations
from agentflow.events import parse_iso

_REPLACED, _REMOVED = "ghe_token_replaced", "ghe_token_removed"
SET_EVENTS = (_REPLACED, _REMOVED)  # the events that say whether a token is stored
TEST_EVENT = "ghe_connection_tested"
SCOPE_NAMES = ("repo", "workflow")  # the classic scopes a connection can pass, in the order shown
_STATE_EVENTS = (_REPLACED, TEST_EVENT, _REMOVED)  # the events that carry the last check, or end it


def log_matches(entry: dict, hostname: str, organization: str) -> bool:
    """True when `entry`'s `host` and `org` are both strings equal, lower-cased, to the pair."""
    host, org = entry.get("host"), entry.get("org")
    return (isinstance(host, str) and isinstance(org, str)
            and host.lower() == hostname.lower() and org.lower() == organization.lower())


def _newest(lines: Sequence[dict], conn: integrations.GheConnection, events: tuple[str, ...]) -> dict | None:
    for entry in reversed(lines):
        if entry.get("event") in events and log_matches(entry, conn.hostname, conn.organization):
            return entry
    return None


def _scopes(value: object) -> list[str] | None:
    """The scope names a log line holds, only the known ones in their own order; None when it holds no list."""
    if not isinstance(value, list):
        return None
    return [name for name in SCOPE_NAMES if name in value]


def _connection_status(conn: integrations.GheConnection, lines: Sequence[dict]) -> dict:
    """One `GheConnectionStatus`. A token is `stored` when the newest replacement or removal line of the pair is a
    replacement. `checked_at` and `scopes` come from the newest replacement, test or removal line, and a removal
    clears them."""
    last_set = _newest(lines, conn, SET_EVENTS)
    checked = _newest(lines, conn, _STATE_EVENTS)
    if checked is not None and checked.get("event") == _REMOVED:
        checked = None
    at = checked.get("at") if checked is not None else None
    return {"index": conn.index, "hostname": conn.hostname, "organization": conn.organization, "token": conn.token,
            "git_auth": conn.git_auth,
            "stored": last_set is not None and last_set.get("event") == _REPLACED,
            "checked_at": at if isinstance(at, str) and parse_iso(at) is not None else None,
            "scopes": _scopes(checked.get("scopes")) if checked is not None else None}


def status(enabled: bool, connections: object, log_lines: Sequence[dict],
           repos: Sequence[host_setup.SetupRepo] = ()) -> dict:
    """The `github_enterprise` object of `GET /api/user-config`. Only a valid connection is listed, under its position
    in the user file's list; with the switch off there are none. `repos` holds, for each, the names of the repositories
    of `repos` it serves."""
    found: list[dict] = []
    if enabled:
        valid, _ = integrations.parse_ghe_connections(connections)
        found = [{**_connection_status(conn, log_lines),
                  "repos": host_setup.served(repos, conn.hostname, conn.organization)} for conn in valid]
    return {"enabled": enabled, "connections": found}


def _env_token_ready(conn: integrations.GheConnection, environ: Mapping[str, str]) -> bool:
    """True for an `env:NAME` connection whose variable is set to a value shaped like a token. An environment
    connection can log neither a stored token nor a test while the switch is off, so the save that turns the switch
    on looks at the variable itself, once: only whether it is set and shaped, and the value is never kept or shown."""
    if not conn.token.startswith("env:") or ghe_auth.SOURCE.fullmatch(conn.token) is None:
        return False
    value = environ.get(conn.token[4:])
    if value is None:
        return False
    value = value[:-1] if value.endswith("\n") else value
    return ghe_auth.TOKEN.fullmatch(value) is not None


def turn_on_allowed(connections: object, log_lines: Sequence[dict], environ: Mapping[str, str] | None = None) -> bool:
    """True when some valid connection has a token stored or has passed its latest test: its newest replacement,
    test or removal line is a replacement, or a test with `ok` exactly true. A later removal cancels both. With
    `environ`, an `env:NAME` connection also counts when NAME is set to a token-shaped value."""
    valid, _ = integrations.parse_ghe_connections(connections)
    for conn in valid:
        if environ is not None and _env_token_ready(conn, environ):
            return True
        newest = _newest(log_lines, conn, _STATE_EVENTS)
        if newest is None:
            continue
        if newest.get("event") == _REPLACED or (newest.get("event") == TEST_EVENT and newest.get("ok") is True):
            return True
    return False
