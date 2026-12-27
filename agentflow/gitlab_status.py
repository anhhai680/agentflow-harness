"""What the dashboard shows of the GitLab connections, and the rule for turning a GitLab switch on (issue-284, P3).

Both are pure: the kind, its switch, the user file's connections and the lines of `integrations.log` go in, a JSON
object or a bool comes out. Nothing here reads a keychain or a token file, and no token, header or reply body is in
what it builds: a connection's `stored`, `checked_at` and `scopes` are the newest log line's facts about its (hostname,
path) pair, by the rules `ghe_status` follows. The log is untrusted input (a file in the user's state folder), so a
line is used only when it is an object whose `host` and `org` are strings that equal the pair, and a value of another
shape is left out. There is no rule for a set `env:NAME` variable: only the log turns a switch on.
"""

from __future__ import annotations

from collections.abc import Sequence

from agentflow import ghe_status, host_setup, integrations_gitlab
from agentflow.events import parse_iso

_REPLACED, _REMOVED = "gitlab_token_replaced", "gitlab_token_removed"
SET_EVENTS = (_REPLACED, _REMOVED)  # the events that say whether a token is stored
TEST_EVENT = "gitlab_connection_tested"
_STATE_EVENTS = (_REPLACED, TEST_EVENT, _REMOVED)  # the events that carry the last check, or end it
_SCOPE = "api"  # the one scope a connection needs


def _newest(lines: Sequence[dict], conn: integrations_gitlab.GitLabConnection, events: tuple[str, ...]) -> dict | None:
    for entry in reversed(lines):
        if (isinstance(entry, dict) and entry.get("event") in events
                and ghe_status.log_matches(entry, conn.hostname, conn.path)):
            return entry
    return None


def _connection_status(conn: integrations_gitlab.GitLabConnection, lines: Sequence[dict]) -> dict:
    """One `GitLabConnectionStatus` without its `repos`. A token is `stored` when the newest replacement or removal line
    of the pair is a replacement. `checked_at` and `scopes` come from the newest replacement, test or removal line, and a
    removal clears them."""
    last_set = _newest(lines, conn, SET_EVENTS)
    checked = _newest(lines, conn, _STATE_EVENTS)
    if checked is not None and checked.get("event") == _REMOVED:
        checked = None
    at = checked.get("at") if checked is not None else None
    scopes = checked.get("scopes") if checked is not None else None
    return {"kind": conn.kind, "index": conn.index, "hostname": conn.hostname, "path": conn.path, "token": conn.token,
            "git_auth": conn.git_auth,
            "stored": last_set is not None and last_set.get("event") == _REPLACED,
            "checked_at": at if isinstance(at, str) and parse_iso(at) is not None else None,
            # shown only when it says the scope passed, or is known to be missing
            "scopes": list(scopes) if scopes in ([_SCOPE], []) else None}


def status(kind: str, enabled: bool, connections: object, log_lines: Sequence[dict],
           repos: Sequence[host_setup.SetupRepo]) -> dict:
    """The `gitlab` or `gitlab_enterprise` object of `GET /api/user-config`. Every valid connection is listed, with the
    switch on or off, under its position in the user file's list. `repos` holds, for each, the names of the repositories
    of `repos` it serves: the longest matching path wins."""
    valid, _ = integrations_gitlab.parse_connections(kind, connections)
    served = host_setup.gitlab_served(repos, valid)
    return {"enabled": enabled, "connections": [
        {**_connection_status(conn, log_lines), "repos": served.get(conn.index, [])} for conn in valid]}


def turn_on_allowed(kind: str, connections: object, log_lines: Sequence[dict]) -> bool:
    """True when some valid connection of `kind` has a token stored or has passed its latest test: its newest
    replacement, test or removal line is a replacement, or a test with `ok` exactly true. A later removal cancels
    both."""
    valid, _ = integrations_gitlab.parse_connections(kind, connections)
    for conn in valid:
        newest = _newest(log_lines, conn, _STATE_EVENTS)
        if newest is None:
            continue
        if newest.get("event") == _REPLACED or (newest.get("event") == TEST_EVENT and newest.get("ok") is True):
            return True
    return False
