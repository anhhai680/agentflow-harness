"""What the dashboard shows of the integrations (issue-156, slice A2, C7): the `integrations` object of
`GET /api/user-config` and the reader of `<user state root>/integrations.log`.

`user_status` is pure: the switches, the user file's connections, the log's lines and the `gh` answer go in, one JSON
object comes out. It never reads a keychain or a token file, and no token, header or reply body is in what it builds:
a connection's `stored`, `checked_at` and `scopes` are the newest `integrations.log` line's facts about its
organization. The log is untrusted input (a file in the user's state folder): `read_log` skips a line that does not
parse, and `user_status` takes only values of the shapes it expects.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from agentflow import integrations, pack, safeio
from agentflow.events import parse_iso
from agentflow.integrations import Switches

LOG_NAME = "integrations.log"
LOG_READ_MAX = 1 << 20  # the last mebibyte of the log is read: the newest lines decide everything shown
SCOPE_NAMES = ("Code", "Build", "Work Items")  # doctor.SCOPES, kept here so this module imports no engine actor
GH_STATES = ("signed_in", "signed_out", "no_gh")
_SET_EVENTS = ("ado_token_replaced", "ado_token_removed")  # the events that say whether a token is stored
_CHECK_EVENTS = ("ado_token_replaced", "ado_connection_tested")  # the events that carry the scopes that passed


def log_path() -> Path:
    """`<user state root>/integrations.log`."""
    return pack.user_state_root() / LOG_NAME


def read_log() -> list[dict]:
    """The log's lines (the last `LOG_READ_MAX` bytes of it), oldest first, each a JSON object; a line that does not
    parse, a line that is not an object and a missing, unreadable or symlinked file are skipped (an empty list)."""
    try:
        raw = safeio.read_tail(log_path(), LOG_READ_MAX)
    except (OSError, ValueError):
        return []
    lines: list[dict] = []
    for text in (raw or b"").decode("utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(text)
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict):
            lines.append(entry)
    return lines


def _scopes(value: object) -> list[str] | None:
    """The scope names a log line holds, only the three known ones in their own order; None when it holds no list."""
    if not isinstance(value, list):
        return None
    return [name for name in SCOPE_NAMES if name in value]


def _newest(lines: Sequence[dict], org: str, events: tuple[str, ...]) -> dict | None:
    for entry in reversed(lines):
        if str(entry.get("org")).lower() == org and entry.get("event") in events:
            return entry
    return None


def _status(index: int, url: str, conn: integrations.Connection, lines: Sequence[dict]) -> dict:
    """One `ConnectionStatus`. A token is `stored` when the newest `ado_token_replaced`/`ado_token_removed` line of the
    organization is a replacement. `checked_at` and `scopes` come from the newest replacement or test line, and a
    removal after it clears them."""
    last_set = _newest(lines, conn.org, _SET_EVENTS)
    stored = last_set is not None and last_set.get("event") == "ado_token_replaced"
    checked = _newest(lines, conn.org, _CHECK_EVENTS + ("ado_token_removed",))
    if checked is not None and checked.get("event") == "ado_token_removed":
        checked = None
    at = checked.get("at") if checked is not None else None
    return {"index": index, "url": url, "token": conn.token, "git_auth": conn.git_auth, "stored": stored,
            "checked_at": at if isinstance(at, str) and parse_iso(at) is not None else None,
            "scopes": _scopes(checked.get("scopes")) if checked is not None else None}


def user_status(switches: Switches, connections: object, log_lines: Sequence[dict], gh: str | None) -> dict:
    """C7's `integrations` object. `connections` is the user file's `azure_devops.connections` as written (its `url`,
    `token` and `git_auth` are the user's own values, served only on the token-guarded user route); only a valid
    connection is listed, under its position in that list. `gh` is `doctor.gh_sign_in`'s answer, and the caller asks
    it only when GitHub is on: with GitHub off it is `None` whatever was passed. With Azure DevOps off there are no
    connections."""
    found: list[dict] = []
    if switches.azure_devops:
        valid, _ = integrations.parse_connections(connections)
        for conn in valid:
            entry = connections[conn.index] if isinstance(connections, list) else {}
            url = entry.get("url") if isinstance(entry, dict) else None
            found.append(_status(conn.index, url if isinstance(url, str) else "", conn, log_lines))
    return {"github": {"enabled": switches.github, "gh": gh if switches.github and gh in GH_STATES else None},
            "azure_devops": {"enabled": switches.azure_devops, "connections": found}}
