"""What a change reaches: the files that use it here, and the rows other repositories hold on it.

Pure: the changed paths, the in-repository users the store gave, and the workspace's links go in as values, an
`Impact` comes out. It reads no file, no store and no clock. A row of the links file is hostile input (the file lives
in the user's state dir, and a run's copy under its runs root): `safe_row` checks every value of it again where it is
used, and a row that fails is dropped and counted, never escaped or printed. A repository's label is free text there,
so it is shown through `label`, which falls back to a hash of the id. Nothing a sibling wrote reaches a line but its
label, repo-relative paths, a key, a line number and two fixed words.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from datetime import datetime, timezone
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agentflow import graph_links, graph_store, sources
from agentflow.graph_http import GRPC, HTTP, key_text
from agentflow.graph_link import Row, matching, safe_path
from agentflow.graph_links import CONFIDENCES, GRAINS, LinkSet, RepoRow
from agentflow.graph_select import language

LABEL = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_HASH = re.compile(r"[0-9a-f]{8}")  # the path hash `pack.repo_id` ends with
KEY = graph_links.KEY
DATE_UNKNOWN = "date unknown"  # what `indexed_on` shows for a `built_at` that dates no day
LINE_MAX = 10_000_000
ROWS_CAP = 20
REPOS_CAP = 10
JSON_CAP = 500  # `--json` is the same rows, uncut up to this many
PATHS_MAX = 500  # changed paths looked at: a link row is compared with each, and a links file can hold 250,000 rows
_MODULE_PREFIX = re.compile(r"(?:py|ns:[a-z]+|type:[a-z]+):")
COMMAND_PATHS = 5  # paths `ready_command` names on each side
ITEM_ID_MAX = 64
RUN_REF = re.compile(r"[A-Za-z0-9._-]{1,64}")  # a run id the title may name


@dataclass(frozen=True)
class Here:
    path: str  # the file that uses a changed path
    kind: str  # imports | references | tests
    target: str  # the changed path


@dataclass(frozen=True)
class RouteAt:
    key: str  # a route key that passed `route_ok`: `http:<METHOD>:<template>` or `grpc:<path>`
    path: str  # the changed path that defines it
    line: int


@dataclass(frozen=True)
class Group:
    repo: str  # the repository's id in the links file
    label: str  # what `label` shows
    commit: str
    built_at: str  # epoch seconds
    rows: tuple[Row, ...]
    more: int  # rows past the cap


@dataclass(frozen=True)
class Impact:
    commit: str  # the commit the store was indexed at
    paths: tuple[str, ...]
    here: tuple[Here, ...]
    here_more: int
    outside: tuple[Group, ...]
    repos_more: int
    off: str  # why there is no second group; empty when links were read
    dropped: int  # rows that failed `safe_row` and that a changed path touches (`graph_link.matching`)
    paths_more: int = 0  # changed paths past the cap, never looked at
    routes: tuple[RouteAt, ...] = ()  # the routes the changed paths define (this repository's store), cut to the cap
    routes_more: int = 0  # routes past the cap, plus those whose key, path or line failed their checks
    routes_capped: bool = False  # the read of the routes stopped at its own cap: `routes_more` is a floor


def label(repo: RepoRow) -> str:
    """The repository's label when it is of `[A-Za-z0-9_.-]{1,64}`, else `repo-<8 hex>`: the id's trailing path hash
    (`pack.repo_id`'s `-<8 hex>`), so it is the same string `graph_workspace.member_id` gives a sanitized id, or, for an
    id with none, 8 hex of the id's sha256. A label is the text of another repository's folder, so it is never shown
    raw."""
    text = repo.label
    if isinstance(text, str) and LABEL.fullmatch(text):
        return text
    ident = str(repo.id)
    head, dash, tail = ident.rpartition("-")
    if dash and head and _HASH.fullmatch(tail):
        return f"repo-{tail}"
    return "repo-" + hashlib.sha256(ident.encode("utf-8", "replace")).hexdigest()[:8]


def indexed_on(built_at: object) -> str:
    """The UTC date (`YYYY-MM-DD`) of an epoch-seconds string, or `DATE_UNKNOWN` when it does not date a year
    1..9999: the one date every view of the links shows (prompts, the PR body, `graph impact`, `status --all`)."""
    try:
        return datetime.fromtimestamp(int(str(built_at)), timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, OverflowError, OSError):
        return DATE_UNKNOWN


def ready_command(consumer_label: str, provider_label: str, run_id: str, consumer_paths: Sequence[str],
                  provider_paths: Sequence[str]) -> str:
    """The line a person runs in the consuming repository to put a check on its backlog:
    `In app: agentflow backlog add impact-<run id> --title "Check lib's change (agentflow run <run id>)" --notes
    "<consumer paths> use <provider paths>"`, each value through `shlex.quote`, at most `COMMAND_PATHS` paths a side.
    The item id is `impact-<run id>` when that is a slug of at most 64 characters, else `impact-` and 8 hex of the run
    id's sha256 (the title names the run by that same form when its id is not `[A-Za-z0-9._-]{1,64}`). Pure: the runner prints it and never runs it."""
    hashed = "impact-" + hashlib.sha256(str(run_id).encode("utf-8", "replace")).hexdigest()[:8]
    ident = f"impact-{run_id}"
    if len(ident) > ITEM_ID_MAX or not sources.MODULE_ID.fullmatch(ident):
        ident = hashed
    ref = run_id if RUN_REF.fullmatch(str(run_id)) else hashed  # the title names the run only by a plain id
    title = f"Check {provider_label}'s change (agentflow run {ref})"
    notes = f"{', '.join(consumer_paths[:COMMAND_PATHS])} use {', '.join(provider_paths[:COMMAND_PATHS])}"
    return (f"In {consumer_label}: agentflow backlog add {shlex.quote(ident)} --title {shlex.quote(title)} "
            f"--notes {shlex.quote(notes)}")


def _str(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def safe_row(row: Row, repos: Mapping[str, RepoRow]) -> bool:
    """Whether every value of `row` passes its check now: the three paths `graph_link.safe_path`, the key's
    character set and the store's grammar for its grain (`graph_store.link_key_fits`), a line int in
    `1..LINE_MAX`, a known grain and confidence, and a consumer among `repos`."""
    try:
        line = row.line
        return (safe_path(row.provider_path) and safe_path(row.package_path) and safe_path(row.consumer_path)
                and _str(row.key, KEY) and type(line) is int and 1 <= line <= LINE_MAX
                and row.grain in GRAINS and row.confidence in CONFIDENCES
                and graph_store.link_key_fits(row.key, row.grain)
                and isinstance(row.consumer, str) and row.consumer in repos)
    except (AttributeError, TypeError):
        return False


def _touched(row: Row, paths: set[str]) -> bool:
    """Whether `matching` would take `row` for `paths`, for a row that failed `safe_row`: one whose paths are not
    even strings cannot be matched, so it is not counted."""
    try:
        return bool(matching([row], paths))
    except (AttributeError, TypeError):
        return False


def row_text(row: Row) -> str:
    """The row as one line: `app/main.py:3 imports toylib.greet (module, exact), from toylib/greet.py`,
    `pyproject.toml depends on pypi/toylib (package, exact)`, or `web.js:5 calls GET /v1/users/{} (http, heuristic),
    from openapi.yaml` (rebuilt from the checked key, each `:` shown as `{}`), `web.cs:7 calls shop.Orders/Reserve (grpc,
    exact), from orders.proto` or `pub.cs:12 publishes msg:orders.placed (message, heuristic), from handler.cs`. The row
    must have passed `safe_row`."""
    how = f"({row.grain}, {row.confidence})"
    if row.grain == "http":
        return f"{row.consumer_path}:{row.line} calls {key_text(row.key) or row.key} {how}, from {row.provider_path}"
    if row.grain == "grpc":
        return f"{row.consumer_path}:{row.line} calls {key_text(row.key) or row.key} {how}, from {row.provider_path}"
    if row.grain == "message":
        return f"{row.consumer_path}:{row.line} publishes {key_text(row.key) or row.key} {how}, from {row.provider_path}"
    if row.grain == "module":
        name = _MODULE_PREFIX.sub("", row.key, count=1)
        return f"{row.consumer_path}:{row.line} imports {name} {how}, from {row.provider_path}"
    if row.grain == "proto":
        if row.key.startswith("protofile:"):
            return f"{row.consumer_path}:{row.line} imports {row.key[len('protofile:'):]} {how}, from {row.provider_path}"
        return f"{row.consumer_path}:{row.line} uses {row.key[len('proto:'):]} {how}, from {row.provider_path}"
    name = row.key[4:] if row.key.startswith("pkg:") else row.key
    if language(row.consumer_path) == "manifest":
        return f"{row.consumer_path} depends on {name} {how}"
    return f"{row.consumer_path}:{row.line} imports {name} {how}"


def route_ok(route: object) -> bool:
    """Whether a `(key, path, line)` row of the store is one a view may show: a key that `graph_http.key_text` rebuilds
    (`http:` or `grpc:`, never a `call:`), a path that passes `graph_link.safe_path` and a line int in `1..LINE_MAX`."""
    try:
        key, path, line = route
        return (isinstance(key, str) and key.startswith((HTTP, GRPC)) and key_text(key) is not None and safe_path(path)
                and type(line) is int and 1 <= line <= LINE_MAX)
    except (TypeError, ValueError):
        return False


def impact(paths: Sequence[str], here: Sequence[Here], links: LinkSet | None, provider: str, *, commit: str, off: str,
           rows_cap: int = ROWS_CAP, repos_cap: int = REPOS_CAP, routes: Sequence[tuple[str, str, int]] = (),
           routes_capped: bool = False) -> Impact:
    """The users of `paths`: `here` (cut to `rows_cap`), and, from `links`, the rows of `provider` that a path
    touches (`graph_link.matching`, after `safe_row`; a row that fails it is counted in `dropped` only when a path
    touches it), grouped by consuming repository in label order. A group holds at most
    `rows_cap` rows, and at most `repos_cap` groups are kept; the rest are counted. `links` None means there are none
    to read, and `off` says why. `routes` are the `graph_store.routes_at` rows of the paths: those that fail `route_ok`
    are left out, the first `rows_cap` of the others are kept, and every other one is counted in `routes_more`;
    `routes_capped` says the read of them stopped at its cap, so more may exist than were counted."""
    kept = tuple(here[:rows_cap])
    good = [RouteAt(*r) for r in routes if route_ok(r)]
    shown_routes = tuple(good[:rows_cap])
    cut = len(routes) - len(shown_routes)
    if links is None:
        return Impact(commit, tuple(paths), kept, len(here) - len(kept), (), 0, off, 0, 0, shown_routes, cut,
                      routes_capped)
    own = links.rows_of(provider)
    wanted = set(paths)
    checked: list[Row] = []
    dropped = 0  # the rows that failed `safe_row` and that a changed path touches; the others are not about it
    for row in own:
        if safe_row(row, links.repos):
            checked.append(row)
        elif _touched(row, wanted):
            dropped += 1
    safe = matching(checked, wanted)
    by_repo: dict[str, list[Row]] = {}
    for row in safe:
        by_repo.setdefault(row.consumer, []).append(row)
    groups = []
    for ident, rows in by_repo.items():
        repo = links.repos[ident]
        ordered = tuple(sorted(rows, key=lambda r: (r.consumer_path, r.line, r.key, r.provider_path, r.grain)))
        groups.append(Group(ident, label(repo), repo.commit, repo.built_at, ordered[:rows_cap],
                            max(len(ordered) - rows_cap, 0)))
    groups.sort(key=lambda g: (g.label, g.repo))
    shown = tuple(groups[:repos_cap])
    return Impact(commit, tuple(paths), kept, len(here) - len(kept), shown, len(groups) - len(shown), off, dropped, 0,
                  shown_routes, cut, routes_capped)
