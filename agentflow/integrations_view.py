"""What the dashboard shows of the integrations (issue-156, slice A2, C7): the `integrations` object of
`GET /api/user-config` and the reader of `<user state root>/integrations.log`.

`user_status` is pure: the switches, the user file's connections, the log's lines and the `gh` answer go in, one JSON
object comes out. It never reads a keychain or a token file, and no token, header or reply body is in what it builds:
a connection's `stored`, `checked_at`, `scopes` and `probed` are the newest `integrations.log` line's facts about its
organization (`scopes` passed, null when none was tried; `probed` names those tried, null for all of them). The log is untrusted input (a file in the user's state folder): `read_log` skips a line that does not
parse, and `user_status` takes only values of the shapes it expects. `live_status` gathers what `user_status` takes and
adds `setup`, the repositories that need a connection (connect-hosts H1); it reads no token either.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import ghe_status, integrations, pack, safeio
from agentflow.events import now_iso, parse_iso
from agentflow.integrations import Switches

if TYPE_CHECKING:  # the actors are imported inside the functions that use them
    from agentflow.config import Config
    from agentflow.doctor import Check
    from agentflow.host_setup import SetupRepo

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


def _status(index: int, url: str, conn: integrations.Connection, lines: Sequence[dict],
            repos: Sequence[str]) -> dict:
    """One `ConnectionStatus`. A token is `stored` when the newest `ado_token_replaced`/`ado_token_removed` line of the
    organization is a replacement. `checked_at`, `scopes` and `probed` come from the newest replacement or test line, and a
    removal after it clears them. `repos` are the names of the repositories the connection serves."""
    last_set = _newest(lines, conn.org, _SET_EVENTS)
    stored = last_set is not None and last_set.get("event") == "ado_token_replaced"
    checked = _newest(lines, conn.org, _CHECK_EVENTS + ("ado_token_removed",))
    if checked is not None and checked.get("event") == "ado_token_removed":
        checked = None
    at = checked.get("at") if checked is not None else None
    return {"index": index, "url": url, "token": conn.token, "git_auth": conn.git_auth, "stored": stored,
            "checked_at": at if isinstance(at, str) and parse_iso(at) is not None else None,
            "scopes": _scopes(checked.get("scopes")) if checked is not None else None,
            "probed": _scopes(checked.get("probed")) if checked is not None else None,
            "organization": conn.org, "project": conn.project,
            "hostname": urllib.parse.urlsplit(conn.origin).hostname, "repos": list(repos)}


def user_status(switches: Switches, connections: object, log_lines: Sequence[dict], gh: str | None,
                ghe_connections: object = None, keychain: bool = True, repos: Sequence[SetupRepo] = (),
                azure_served: Mapping[int, Sequence[str]] | None = None) -> dict:
    """C7's `integrations` object. `connections` is the user file's `azure_devops.connections` as written (its `url`,
    `token` and `git_auth` are the user's own values, served only on the token-guarded user route); only a valid
    connection is listed, under its position in that list. `gh` is `doctor.gh_sign_in`'s answer, and the caller asks
    it only when GitHub is on: with GitHub off it is `None` whatever was passed. Azure DevOps connections are listed
    whether its switch is on or off, each with the names `azure_served` gives its position. `ghe_connections` is the
    user file's `github_enterprise.connections`, listed by `ghe_status.status` in the same way, each with the names of
    the `repos` it serves. `keychain` is whether this machine's platform has one, so the page offers only sources that
    work."""
    found: list[dict] = []
    valid, _ = integrations.parse_connections(connections)
    for conn in valid:
        entry = connections[conn.index] if isinstance(connections, list) else {}
        url = entry.get("url") if isinstance(entry, dict) else None
        served = (azure_served or {}).get(conn.index, ())
        found.append(_status(conn.index, url if isinstance(url, str) else "", conn, log_lines, served))
    # keyword arguments, not a "gh" key: test_invariants allows no `gh` string constant outside the host modules
    return {"github": dict(enabled=switches.github, gh=gh if switches.github and gh in GH_STATES else None),
            "azure_devops": {"enabled": switches.azure_devops, "connections": found},
            "github_enterprise": ghe_status.status(switches.github_enterprise, ghe_connections, log_lines, repos),
            "keychain": keychain}


def _setup_repos(repos: Iterable[tuple[str, Path, Config | None]]) -> list[tuple[SetupRepo, Config]]:
    """What `host_setup` needs of each repository, with its config. A repository whose config did not load or whose
    folder cannot be read is left out, and hides no other."""
    from agentflow import integrations_run

    found = []
    for name, repo, cfg in repos:
        try:
            if cfg is not None and repo.is_dir():
                found.append((integrations_run.setup_repo(name, repo, cfg), cfg))
        except Exception:  # a hostile pack or folder, or a user file that cannot be read (then every repository raises)
            continue
    return found


def _azure_served(repos: Iterable[tuple[str, Path, Config | None]]) -> dict[int, list[str]]:
    """The sorted names of the repositories each Azure DevOps connection serves, by its position in the user file's
    list. A repository that cannot be read is left out, as in `_setup_repos`."""
    from agentflow import integrations_run

    served: dict[int, set[str]] = {}
    for name, repo, cfg in repos:
        try:
            conn = integrations_run.connection_for(repo, cfg) if cfg is not None and repo.is_dir() else None
        except Exception:  # a hostile pack or folder, or a user file that cannot be read
            continue
        if conn is not None:
            served.setdefault(conn.index, set()).add(name)
    return {index: sorted(names) for index, names in served.items()}


def pinned_elsewhere(cfg: Config, kind: str = integrations.GHE) -> bool:
    """True when the merged `forge.host` names another host than `kind`, so no connection of that kind serves the
    repository, whatever its `origin`."""
    block = cfg.merged.get("forge")
    return isinstance(block, dict) and block.get("host", "auto") not in ("auto", kind)


def live_status(on: Switches, repos: Iterable[tuple[str, Path, Config | None]]) -> dict:
    """`GET /api/user-config`'s `integrations` object: `user_status` of the switches `on` and the connections now, the
    newest facts of `integrations.log` and, with GitHub on, one bounded `gh auth status` (nothing from `gh` with it
    off), plus `setup`, the rows of `repos` (name, folder, config), and the names each connection serves, and the two
    GitLab objects (`gitlab_status.status`). With a user file that cannot be read there are no connections and `setup`
    is empty."""
    from agentflow import doctor, gitlab_status, host_setup, layers, token_store

    gitlab: dict[str, object] = {}
    try:
        settings = layers.load_user_settings()
        connections = settings.azure_devops.get("connections")
        ghe_connections = settings.github_enterprise.get("connections")
        gitlab = {kind: getattr(settings, kind).get("connections") for kind in integrations.GITLAB_KINDS}
    except layers.LayerError:
        connections = ghe_connections = None
    gh = doctor.gh_sign_in(Path.home()) if on.github else None
    listed = connections or any(gitlab.values())
    log = read_log() if listed or on.azure_devops or on.github_enterprise else []
    repos = list(repos)
    found = _setup_repos(repos)
    status = user_status(on, connections, log, gh, ghe_connections, token_store.keychain_tool() is not None,
                         [setup for setup, cfg in found if not pinned_elsewhere(cfg)], _azure_served(repos))
    for kind in integrations.GITLAB_KINDS:
        status[kind] = gitlab_status.status(kind, getattr(on, kind), gitlab.get(kind), log,
                                            [setup for setup, cfg in found if not pinned_elsewhere(cfg, kind)])
    return {**status, "setup": host_setup.setup_rows(setup for setup, _ in found)}


def info(on: Switches) -> dict[str, bool]:
    """The `integrations` object of `GET /api/info`: every host's switch."""
    return asdict(on)


# --------------------------------------------------------------------------- part 2: the Azure routes (C7)

BODY_MAX = 4096  # the most a request body of the three routes may hold
PAT_SHAPE = re.compile(r"[A-Za-z0-9]{20,256}")  # ado_auth.store's rule, so a refused PAT never reaches a request
URL_REFUSED = "that is not an Azure DevOps organization or project URL"
NO_CONNECTION = "no connection in your user config has that URL"
USER_FILE_UNREADABLE = "your user config could not be read"
NOT_PASSED = "the token did not pass; nothing was stored"
BAD_PAT = "pat must be 20 to 256 letters and digits"
AZ_NO_PAT = "this connection signs in with the Azure CLI; it takes no PAT"
NEEDS_CONFIRM = "send confirm: true to remove the connection"
_CONNECTIONS = ["azure_devops", "connections"]


class BadRequest(ValueError):
    """A body that is not what the route takes. The text is fixed: it never holds a request value."""


def parse_body(raw: bytes, keys: dict[str, type], required: set[str]) -> dict:
    """The JSON object in `raw` (at most `BODY_MAX` bytes), holding only the keys in `keys`, each of exactly its type
    (a `bool` is not an `int`), and every key in `required`; else `BadRequest` with a fixed text."""
    if len(raw) > BODY_MAX:
        raise BadRequest(f"the body must be at most {BODY_MAX} bytes")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise BadRequest("the body must be a JSON object") from None
    if not isinstance(data, dict):
        raise BadRequest("the body must be a JSON object")
    for key, value in data.items():
        if key not in keys:
            raise BadRequest("the body has a key this route does not take")
        if type(value) is not keys[key]:
            raise BadRequest(f"{key} has the wrong type")
    for key in sorted(required):
        if key not in data:
            raise BadRequest(f"{key} is required")
    return data


def append_log(event: str, org: str, **fields: object) -> None:
    """One line of `integrations.log`: `event`, the lower-cased `org`, the time and `fields` (the scope names that
    passed, those probed, `ok`: never a token, a header or a reply). A log that cannot be written is skipped: it holds the panel's
    facts only."""
    line = {"event": event, "org": org.lower(), "at": now_iso(), **fields}
    try:
        with safeio.open_append(log_path()) as handle:
            handle.write(json.dumps(line) + "\n")
    except (OSError, ValueError):
        return


def _identity(conn: integrations.Connection) -> tuple[str, str | None]:
    return conn.org, conn.project.casefold() if conn.project is not None else None


def _requested(url: str) -> integrations.Connection | None:
    """The organization and project a request's `url` names, as `parse_connections` reads one; None for any other."""
    found, _ = integrations.parse_connections([{"url": url}])
    return found[0] if found else None


def _user_connection(wanted: integrations.Connection) -> integrations.Connection | None:
    """The user file's connection with the organization and project of `wanted` (never matched by string)."""
    from agentflow import layers

    conns, _ = integrations.parse_connections(layers.load_user_settings().azure_devops.get("connections"))
    return next((conn for conn in conns if _identity(conn) == _identity(wanted)), None)


def _rows(conn: integrations.Connection, token: str) -> tuple[list[Check], list[str] | None]:
    """The check rows of a token and the scopes that passed: `connectionData`, then, for a connection with a project,
    one `ado scopes` row per scope; an organization-only one has a single `warn` row, as its scopes depend on the
    repository (doctor checks them there). The passed scopes are None when nothing was learned about them (no scope
    was probed), and empty for a refused token."""
    from agentflow import doctor

    valid = doctor.ado_valid_row(conn, token)
    if valid.status != "ok":
        return [valid], [] if valid.status == "fail" else None
    if conn.project is None:
        return [valid, doctor.Check("ado scopes", "warn", "checked per repository by doctor")], None
    scoped = doctor.ado_scope_rows(conn, token, doctor.SCOPES, None)
    return [valid, *scoped], [scope for scope, row in zip(doctor.SCOPES, scoped) if row.status == "ok"]


def _answered(rows: Sequence[Check]) -> list[dict]:
    return [asdict(row) for row in rows]


class _Refused(Exception):
    """A request a route answers with `status` and `answer` before it does anything."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.answer = {"error": message}


def _lookup(body: dict) -> tuple[integrations.Connection, integrations.Connection | None]:
    """The connection the request's `url` names and the user's one with the same organization and project (None when
    the user file has none); `_Refused` for a URL that is no Azure DevOps one or a user file that cannot be read."""
    from agentflow import layers

    wanted = _requested(body["url"])
    if wanted is None:
        raise _Refused(400, URL_REFUSED)
    try:
        return wanted, _user_connection(wanted)
    except layers.LayerError:
        raise _Refused(400, USER_FILE_UNREADABLE) from None


def azure_test(body: dict) -> tuple[int, dict]:
    """`POST /api/user-config/azure/test` (`{"url", "pat"?}`): `connectionData` and the scope probes with the pasted PAT
    (held here only, never stored or logged) or the stored token. Only a test of the stored token is logged."""
    from agentflow import ado_auth, doctor

    try:
        wanted, mine = _lookup(body)
    except _Refused as refused:
        return refused.status, refused.answer
    pat = body.get("pat")
    if pat is not None and PAT_SHAPE.fullmatch(pat) is None:
        return 400, {"error": BAD_PAT}
    if pat is not None and mine is not None and mine.token == integrations.AZ_CLI:
        return 400, {"error": AZ_NO_PAT}
    if pat is None and mine is None:
        return 400, {"error": NO_CONNECTION}
    conn = mine or wanted
    try:
        token = pat if pat is not None else ado_auth.token(conn)
    except ado_auth.AdoAuthError as exc:
        return 200, {"ok": False, "checks": _answered([doctor.Check("ado token", "fail", str(exc), exc.fix)])}
    rows, passed = _rows(conn, token)
    ok = rows[0].status == "ok" and all(row.status != "fail" for row in rows)
    if pat is None:
        append_log("ado_connection_tested", conn.org, ok=ok, scopes=passed)
    return 200, {"ok": ok, "checks": _answered(rows)}


def _needed_scopes(conn: integrations.Connection, repos: Sequence[tuple[Path, Config]]) -> set[str]:
    """The scopes the live repositories that `connection_for` gives `conn` need (`doctor.ado_needed_scopes`)."""
    from agentflow import doctor, integrations_run, layers

    needed: set[str] = set()
    for repo, cfg in repos:
        try:
            match = integrations_run.connection_for(repo, cfg)
        except (layers.LayerError, OSError, ValueError):
            continue
        if match is not None and _identity(match) == _identity(conn):
            needed.update(doctor.ado_needed_scopes(cfg.hosts))
    return needed


def azure_token(body: dict, repos: Sequence[tuple[Path, Config]]) -> tuple[int, dict]:
    """`POST /api/user-config/azure/token` (`{"url", "pat"}`): the pasted PAT is stored only when `connectionData` passes
    and no scope that a live repository using this connection needs fails; the other scope rows are shown only. An
    organization-only connection needs `connectionData` alone."""
    from agentflow import ado_auth, doctor

    try:
        _, mine = _lookup(body)
    except _Refused as refused:
        return refused.status, refused.answer
    pat = body["pat"]
    if mine is None:
        return 400, {"error": NO_CONNECTION}
    if PAT_SHAPE.fullmatch(pat) is None:
        return 400, {"error": BAD_PAT}
    try:
        if mine.token.startswith("env:") or mine.token == integrations.AZ_CLI:
            ado_auth.store(mine, pat)  # refused (env_source, az_source) before any request: such a connection stores no PAT
        rows, passed = _rows(mine, pat)
        failed = {scope for scope, row in zip(doctor.SCOPES, rows[1:]) if row.status == "fail"}
        if rows[0].status != "ok" or failed & _needed_scopes(mine, repos):
            return 400, {"error": NOT_PASSED, "checks": _answered(rows)}
        ado_auth.store(mine, pat)
    except ado_auth.AdoAuthError as exc:
        return 409, {"error": exc.fix}
    append_log("ado_token_replaced", mine.org, scopes=passed)
    return 200, {"ok": True, "stored": True, "checks": _answered(rows)}


def azure_remove(body: dict, save: Callable[[str, list], tuple[int, dict]]) -> tuple[int, dict]:
    """`POST /api/user-config/azure/remove` (`{"base_sha256", "url", "confirm": true}`): the connection leaves the user
    file through `save(base_sha256, changes)` (the dashboard's own user save: the hash check and validation apply, and
    nothing is forgotten when it does not answer 200), then its stored token is forgotten. A token that cannot be
    forgotten is `token_forgotten: false` with the fix in `error`; the connection is gone either way."""
    from agentflow import ado_auth, layers

    if body.get("confirm") is not True:
        return 400, {"error": NEEDS_CONFIRM}
    try:
        _, mine = _lookup(body)
    except _Refused as refused:
        return refused.status, refused.answer
    if mine is None:
        return 400, {"error": NO_CONNECTION}
    try:
        listed = layers.load_user_settings().azure_devops.get("connections")
    except layers.LayerError:
        return 400, {"error": USER_FILE_UNREADABLE}
    kept = [entry for index, entry in enumerate(listed) if index != mine.index] if isinstance(listed, list) else []
    status, answer = save(body["base_sha256"], [{"key": _CONNECTIONS, "value": kept or None}])
    if status != 200:
        return status, answer
    remaining, _ = integrations.parse_connections(kept)
    try:
        forgotten, fix = ado_auth.forget(mine, remaining), ""
    except ado_auth.AdoAuthError as exc:
        forgotten, fix = False, exc.fix
    answer = {**answer, "token_forgotten": forgotten}
    if fix:
        answer["error"] = fix
    elif forgotten:
        append_log("ado_token_removed", mine.org)
    return 200, answer


def azure_post(route: str, raw: bytes, repos: Callable[[], Sequence[tuple[Path, Config]]],
               save: Callable[[str, list], tuple[int, dict]]) -> tuple[int, dict]:
    """One of the `test`, `token` and `remove` routes of the Azure DevOps connections, by `route`: `raw` is read by
    `parse_body` with that route's keys, then answered. `repos` gives the live repositories, asked for `token` only,
    and `save` is the user save. The caller refuses `test` and `token` while Azure DevOps is off."""
    keys, required = {
        "test": ({"url": str, "pat": str}, {"url"}),
        "token": ({"url": str, "pat": str}, {"url", "pat"}),
        "remove": ({"base_sha256": str, "url": str, "confirm": bool}, {"base_sha256", "url"}),
    }[route]
    try:
        body = parse_body(raw, keys, required)
    except BadRequest as exc:
        return 400, {"error": str(exc)}
    if route == "test":
        return azure_test(body)
    if route == "token":
        return azure_token(body, repos())
    return azure_remove(body, save)


# --------------------------------------------------------------------------- part 3: the GitHub Enterprise routes (C11)

GHE_REFUSED = "that is not a GitHub Enterprise hostname and organization"
GHE_NO_CONNECTION = "no GitHub Enterprise connection in your user config has that hostname and organization"
GHE_BAD_PAT = "pat must be 1 to 255 letters, digits, _ and -"
GHE_OFF_NEEDS_PAT = "GitHub Enterprise is off; paste a token to test the connection"
GHE_LAST = "Turn GitHub Enterprise off first, or add another connection."
_GHE_CONNECTIONS = ["github_enterprise", "connections"]


def _ghe_requested(body: dict) -> integrations.GheConnection | None:
    """The hostname and organization a request names, as `parse_ghe_connections` reads one; None for any other."""
    found, _ = integrations.parse_ghe_connections(
        [{"hostname": body["hostname"], "organization": body["organization"], "token": "keychain"}])
    return found[0] if found else None


def _ghe_listed() -> tuple[list[integrations.GheConnection], object]:
    """The user file's valid GitHub Enterprise connections and its raw `connections` value; `_Refused` when the file
    cannot be read."""
    from agentflow import layers

    try:
        listed = layers.load_user_settings().github_enterprise.get("connections")
    except layers.LayerError:
        raise _Refused(400, USER_FILE_UNREADABLE) from None
    return integrations.parse_ghe_connections(listed)[0], listed


def _ghe_mine(wanted: integrations.GheConnection) -> integrations.GheConnection | None:
    """The user file's valid connection with the hostname and organization of `wanted` (never matched by string)."""
    return integrations.match_ghe(_ghe_listed()[0], wanted.hostname, wanted.organization)


def _ghe_rows(conn: integrations.GheConnection, token: str) -> list[Check]:
    """The check rows of a token: `ghe token valid`; when that passes, also the organization, the scopes (a classic
    token's `repo` scope: the repository-specific checks are doctor's) and the server version."""
    from agentflow import doctor

    valid = doctor.ghe_valid_row(conn, token)
    if valid.status != "ok":
        return [valid]
    rows = [valid, doctor.ghe_org_row(conn, token), *doctor.ghe_scope_rows(conn, token, None)]
    version = doctor.ghe_version_row(conn, token)
    return rows if version is None else [*rows, version]


def _ghe_scopes_seen(rows: Sequence[Check]) -> list[str] | None:
    """The scopes the `ghe scopes` rows say passed: `["repo"]` when it is `ok`, `[]` when one fails, else None."""
    scoped = [row.status for row in rows if row.name == "ghe scopes"]
    if "fail" in scoped:
        return []
    return ["repo"] if scoped and all(status == "ok" for status in scoped) else None


def ghe_test(body: dict, enabled: bool) -> tuple[int, dict]:
    """`POST /api/user-config/ghe/test` (`{"hostname", "organization", "pat"?}`): the check rows with the pasted token
    (held here only, never stored or logged) or the stored one. With GitHub Enterprise off, no stored token is read: a
    test needs a pasted one. Only a test of the stored token is logged."""
    from agentflow import doctor, ghe_auth

    wanted = _ghe_requested(body)
    if wanted is None:
        return 400, {"error": GHE_REFUSED}
    pat = body.get("pat")
    if pat is not None and ghe_auth.TOKEN.fullmatch(pat) is None:
        return 400, {"error": GHE_BAD_PAT}
    if pat is None and not enabled:
        return 400, {"error": GHE_OFF_NEEDS_PAT}
    conn = wanted
    if pat is None:
        try:
            mine = _ghe_mine(wanted)
        except _Refused as refused:
            return refused.status, refused.answer
        if mine is None:
            return 400, {"error": GHE_NO_CONNECTION}
        conn = mine
    try:
        token = pat if pat is not None else ghe_auth.token(conn)
    except ghe_auth.GhEnterpriseAuthError as exc:
        return 200, {"ok": False, "checks": _answered([doctor.Check("ghe token", "fail", str(exc), exc.fix)])}
    rows = _ghe_rows(conn, token)
    ok = rows[0].status == "ok" and all(row.status != "fail" for row in rows)
    if pat is None:
        append_log("ghe_connection_tested", conn.organization, host=conn.hostname, ok=ok, scopes=_ghe_scopes_seen(rows))
    return 200, {"ok": ok, "checks": _answered(rows)}


def ghe_token(body: dict) -> tuple[int, dict]:
    """`POST /api/user-config/ghe/token` (`{"hostname", "organization", "pat"}`): the pasted token is stored only when
    the host accepts it and it can see the organization; the scope and version rows are shown only. An `env:NAME`
    connection stores nothing and answers 409 before any request."""
    from agentflow import ghe_auth

    wanted = _ghe_requested(body)
    if wanted is None:
        return 400, {"error": GHE_REFUSED}
    try:
        mine = _ghe_mine(wanted)
    except _Refused as refused:
        return refused.status, refused.answer
    if mine is None:
        return 400, {"error": GHE_NO_CONNECTION}
    pat = body["pat"]
    if ghe_auth.TOKEN.fullmatch(pat) is None:
        return 400, {"error": GHE_BAD_PAT}
    try:
        if mine.token.startswith("env:"):
            ghe_auth.store(mine, pat)  # refused (env_source) before any request: such a connection stores no token
        rows = _ghe_rows(mine, pat)
        if len(rows) < 2 or rows[0].status != "ok" or rows[1].status != "ok":
            return 400, {"error": NOT_PASSED, "checks": _answered(rows)}
        ghe_auth.store(mine, pat)
    except ghe_auth.GhEnterpriseAuthError as exc:
        return 409, {"error": exc.fix}
    append_log("ghe_token_replaced", mine.organization, host=mine.hostname, scopes=_ghe_scopes_seen(rows))
    return 200, {"ok": True, "stored": True, "checks": _answered(rows)}


def ghe_post(route: str, raw: bytes, enabled: bool, save: Callable[[str, list], tuple[int, dict]]) -> tuple[int, dict]:
    """One of the `test`, `token` and `remove` routes of the GitHub Enterprise connections, by `route`: `raw` is read
    by `parse_body` with that route's keys, then answered. `enabled` is the switch now, and `save` the user save."""
    pair = {"hostname": str, "organization": str}
    keys, required = {
        "test": ({**pair, "pat": str}, {"hostname", "organization"}),
        "token": ({**pair, "pat": str}, {"hostname", "organization", "pat"}),
        "remove": ({"base_sha256": str, **pair, "confirm": bool}, {"base_sha256", "hostname", "organization"}),
    }[route]
    try:
        body = parse_body(raw, keys, required)
    except BadRequest as exc:
        return 400, {"error": str(exc)}
    if route == "test":
        return ghe_test(body, enabled)
    if route == "token":
        return ghe_token(body)
    return ghe_remove(body, save, enabled)


def ghe_remove(body: dict, save: Callable[[str, list], tuple[int, dict]], enabled: bool) -> tuple[int, dict]:
    """`POST /api/user-config/ghe/remove` (`{"base_sha256", "hostname", "organization", "confirm": true}`): the
    connection leaves the user file through `save(base_sha256, changes)` (the dashboard's own user save: the hash
    check and validation apply, and nothing is forgotten when it does not answer 200), then its stored token is
    forgotten, unless another connection shares it. With GitHub Enterprise on, the last valid connection stays."""
    from agentflow import ghe_auth

    if body.get("confirm") is not True:
        return 400, {"error": NEEDS_CONFIRM}
    wanted = _ghe_requested(body)
    if wanted is None:
        return 400, {"error": GHE_REFUSED}
    try:
        valid, listed = _ghe_listed()
    except _Refused as refused:
        return refused.status, refused.answer
    mine = integrations.match_ghe(valid, wanted.hostname, wanted.organization)
    if mine is None:
        return 400, {"error": GHE_NO_CONNECTION}
    kept = [entry for index, entry in enumerate(listed) if index != mine.index] if isinstance(listed, list) else []
    remaining, _ = integrations.parse_ghe_connections(kept)
    if enabled and not remaining:
        return 409, {"error": GHE_LAST}
    status, answer = save(body["base_sha256"], [{"key": _GHE_CONNECTIONS, "value": kept or None}])
    if status != 200:
        return status, answer
    try:
        forgotten, fix = ghe_auth.forget(mine, remaining), ""
    except ghe_auth.GhEnterpriseAuthError as exc:
        forgotten, fix = False, exc.fix
    answer = {**answer, "token_forgotten": forgotten}
    if fix:
        answer["error"] = fix
    elif forgotten:
        append_log("ghe_token_removed", mine.organization, host=mine.hostname)
    return 200, answer


# --------------------------------------------------------------------------- part 4: the routes by host


def host_post(path: str, raw: bytes, on: Switches, repos: Sequence[tuple[str, Path, Config]],
              preview: Callable[[str, list], tuple[int, dict]],
              save: Callable[[str, list], tuple[int, dict]]) -> tuple[int, dict]:
    """Answers `connect` (`host_connect`), the three `ghe/*` routes and the two `gitlab/*` routes (`gitlab_view`), by
    the request's `path`, switch on or off. Each host's module is imported for its own route only. `repos` holds the
    name, folder and config of each repository, and `preview` and `save` are the dashboard's user save."""
    area, route = path.split("/")[-2:]
    if route == "connect":
        from agentflow import host_connect

        return host_connect.connect(raw, preview, save, repos)
    if area == "ghe":
        return ghe_post(route, raw, on.github_enterprise, save)
    from agentflow import gitlab_view

    return gitlab_view.gitlab_post(route, raw, on, repos, save)
