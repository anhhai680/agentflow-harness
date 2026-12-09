"""What the dashboard's Graph tab offers to pick (K9v §5): the four lists, and the aggregate counts of a store.

`aggregate` reads four small facts of one store (how many files and routes it holds, the languages of its files, the
commit and date it indexes, and its routes by bucket) and nothing else: four bounded queries, no node text, no path.
`role` turns an aggregate into the repository's fixed role label with no further read. A sibling repository's
store is hostile input, so each value is checked against a fixed shape (a language must be one `graph_select` can
assign, a commit must be hex) and a store that cannot be read, or is interrupted, gives `EMPTY`. It never raises.

`choices` builds one list (`repos`, `dirs`, `entries` or `targets`) from stores the caller opened. It reads no file and
no clock. Every row's label goes through `graph_diagram.clean` and every key is a checked key or `""`; no text a node
carries (its `text`, `summary` or `signature`) reaches a row. The `repos` list reads each member's store only through
`aggregate`; the other three read the one store of the serving repository. A store that cannot be read raises
(`graph_store.Unusable` or `sqlite3.Error`) for those three, and the caller answers it as no index.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from agentflow import graph_card, graph_impact, graph_links, graph_store, graph_walk
from agentflow.context_pack import SAFE_ID
from agentflow.graph_diagram import clean
from agentflow.graph_model import Node
from agentflow.graph_select import LANGUAGES
from agentflow.graph_workspace import Member

LISTS = ("repos", "dirs", "entries", "targets", "entities")
ROWS_MAX = 200  # the rows of all groups together
ROOTS_MAX = 50
ENTITY_GROUPS = ("Entities", "Tables", "Client state")
TARGETS_READ_MAX = 5000  # the candidates of one `targets` group read before the sort
LOOKED_FOR: Mapping[str, str] = MappingProxyType({
    "csharp": "controllers, minimal APIs, MVC pages, Razor Pages",
    "razor": "Razor Pages",
    "typescript": "Express, Fastify, Koa and NestJS routes, Next.js, React Router, Angular and Vue screens",
    "tsx": "Express, Fastify, Koa and NestJS routes, Next.js, React Router, Angular and Vue screens",
    "javascript": "Express, Fastify, Koa and NestJS routes, Next.js, React Router, Angular and Vue screens",
    "python": "FastAPI and Flask routes",
    "java": "Spring routes",
    "openapi": "OpenAPI operations",
    "envoy": "Envoy routes",
    "proto": "gRPC services",
})  # a language -> the readers the engine has for it
NO_READER = "no reader for these languages"
NO_SOURCE = "no source files"
LOOKED_LANGS = 5  # the languages `looked_for` names
PACK, GIT_ONLY = "pack", "git only"  # the `repos` list's groups
DIRECTORIES, ROOTS, START = "Directories", "Roots (inferred)", "Start from code"
TARGET_GROUPS = (("Entities", ("stores",)), ("Interfaces", ("binds", "inherits")), ("Methods", ("calls",)))
IGNORED_LANGS = ("markdown", "manifest")  # counted as files, never named as a repository's language
LANGS_MAX = 64  # the most `files.lang` groups read
COMMIT_CHARS = 8
VALUE_CHARS = 65  # the longest part of a language, commit or date read (a commit is at most 64 characters)
_FAILURES = (sqlite3.Error, graph_store.Unusable, ValueError, TypeError, OverflowError, MemoryError)


ROLES = ("service", "web", "library", "contracts", "deploy")  # the fixed order: the legend's and the colours'
CONTRACT_LANGS = ("openapi", "proto")
NOT_CODE = IGNORED_LANGS + CONTRACT_LANGS + ("schema",)  # every other language of graph_select.LANGUAGES is code
BUCKETS = ("server", "screen", "contract")  # the only bucket names the route query's answer may hold


@dataclass(frozen=True)
class Aggregate:
    files: int
    routes: int
    language: str  # the source language with the most files, or ""
    langs: tuple[tuple[str, int], ...]  # source languages by count (descending), then name
    commit: str  # 8 hex, or ""
    indexed_on: str  # `YYYY-MM-DD`, or `graph_impact.DATE_UNKNOWN`
    readable: bool = False  # True only when every query succeeded; `EMPTY` keeps False
    server_routes: int = 0  # route nodes not keyed `screen:` whose file is not an `openapi` or `proto` one
    screen_routes: int = 0  # route nodes keyed `screen:`
    manifests: int = 0  # files of language `manifest`
    markdown: int = 0  # files of language `markdown`


EMPTY = Aggregate(0, 0, "", (), "", graph_impact.DATE_UNKNOWN)


def _count(value: object) -> int:
    return value if type(value) is int and value >= 0 else 0


def aggregate(conn: sqlite3.Connection) -> Aggregate:
    """The counts of `conn`'s store: four queries, each bounded. A value of the wrong type is skipped, and a language
    outside `graph_select.LANGUAGES` is dropped. The route query answers only the fixed bucket names and counts (no
    node text), at most three rows, and keeps a bucket only when its count is a non-negative int. `EMPTY` on any
    failure of the read."""
    try:
        marks = ", ".join("?" * len(graph_store.HAS_NODES))
        # A value is cut to `VALUE_CHARS` in SQL, so a hostile store cannot make this read a long text into memory.
        groups = conn.execute(
            f"SELECT substr(lang, 1, {VALUE_CHARS}) AS name, COUNT(*) FROM files WHERE state IN ({marks}) "
            f"GROUP BY name ORDER BY 2 DESC, 1 LIMIT {LANGS_MAX}",
            graph_store.HAS_NODES,
        ).fetchall()
        routes = conn.execute("SELECT COUNT(*) FROM nodes WHERE kind = 'route' AND trust != 'model'").fetchone()
        meta = dict(conn.execute(
            f"SELECT key, substr(value, 1, {VALUE_CHARS}) FROM meta WHERE key IN ('commit', 'built_at')").fetchall())
        buckets = conn.execute(
            "SELECT CASE WHEN substr(n.name, 1, 7) = 'screen:' THEN 'screen' "
            "WHEN f.lang IN ('openapi', 'proto') THEN 'contract' ELSE 'server' END AS bucket, COUNT(*) "
            "FROM nodes n LEFT JOIN files f ON f.path = n.path "
            "WHERE n.kind = 'route' AND n.trust != 'model' GROUP BY bucket LIMIT 3").fetchall()
        sizes = {name: n for name, n in buckets if isinstance(name, str) and name in BUCKETS and type(n) is int and n >= 0}
        counts = {lang: n for lang, n in groups if isinstance(lang, str) and lang in LANGUAGES and type(n) is int}
        langs = tuple(sorted(((lang, n) for lang, n in counts.items() if lang not in IGNORED_LANGS),
                             key=lambda item: (-item[1], item[0])))
        commit, built_at = meta.get("commit"), meta.get("built_at")
        short = commit[:COMMIT_CHARS] if isinstance(commit, str) and graph_links.COMMIT.fullmatch(commit) else ""
        dated = built_at if isinstance(built_at, str) and graph_links.EPOCH.fullmatch(built_at) else None
        return Aggregate(sum(counts.values()), _count(routes[0] if routes else 0), langs[0][0] if langs else "", langs,
                         short, graph_impact.indexed_on(dated), True, sizes.get("server", 0), sizes.get("screen", 0),
                         counts.get("manifest", 0), counts.get("markdown", 0))
    except _FAILURES:
        return EMPTY


def role(agg: Aggregate, imported: bool) -> str:
    """A repository's role: the first of seven rules that holds (spec §3), a `ROLES` value or `""`. Pure, and it reads
    only `agg`'s integers and `langs`. `imported` is whether another repository of the workspace consumes this one's
    modules or packages."""
    try:
        if not agg.readable:  # a store that failed to read is never `deploy`
            return ""
        code = sum(n for lang, n in agg.langs if lang not in NOT_CODE)
        tsx = dict(agg.langs).get("tsx", 0)
        contract_files = sum(n for lang, n in agg.langs if lang in CONTRACT_LANGS)
        if code == 0 and contract_files > 0:
            return "contracts"
        if agg.screen_routes > agg.server_routes or (agg.server_routes == 0 and 2 * tsx > code):
            return "web"
        if agg.server_routes > 0:
            return "service"
        if agg.screen_routes == 0 and imported:
            return "library"
        if agg.manifests > 0 and agg.files == agg.manifests + agg.markdown:
            return "deploy"
        return ""
    except (TypeError, ValueError, AttributeError, OverflowError):
        return ""


# --- the lists ---

Build = Callable[[int], tuple[list[dict], int]]  # room -> (at most `room` rows, how many rows the group holds)


def _row(ident: str, label: str, kind: str, *, key: str = "", inferred: bool = False, files: int = 0, routes: int = 0,
         tests: int = 0, indexed_on: str = "") -> dict:
    """One row, every key present: the label cleaned, the key only if it passes `SAFE_ID`."""
    return {"id": ident, "key": key if SAFE_ID.fullmatch(key) else "", "label": clean(label), "kind": kind,
            "inferred": inferred, "counts": {"files": files, "routes": routes, "tests": tests}, "indexed_on": indexed_on}


def _node(conn: sqlite3.Connection, node_id: str) -> Node | None:
    """The node `node_id` names unless its trust is `model` or its row holds a value of another type."""
    try:
        found = graph_store.node(conn, node_id)
    except graph_store.Unusable:
        return None
    return found if found is not None and found.trust != "model" else None


def _plain_path(path: str) -> bool:
    """Whether `path` is a repository path: relative, within `graph_walk.TEXT_MAX`, no control character or backslash and
    no empty, `.` or `..` segment."""
    return (0 < len(path) <= graph_walk.TEXT_MAX and "\\" not in path and path.isprintable() and not path.startswith("/")
            and all(part not in ("", ".", "..") for part in path.split("/")))


def _paths(conn: sqlite3.Connection, ids: Mapping[str, tuple[str, str]]) -> list[str]:
    """The repository's indexed paths that have a `file` or `doc` node (`ids`), in path order."""
    marks = ", ".join("?" * len(graph_store.HAS_NODES))
    rows = conn.execute(f"SELECT path FROM files WHERE state IN ({marks})", graph_store.HAS_NODES)
    return sorted({row[0] for row in rows if type(row[0]) is str and row[0] in ids and _plain_path(row[0])})


def _file_row(path: str, ident: str, kind: str, routes: int) -> dict:
    return _row(ident, path.rpartition("/")[2], kind, files=1, routes=routes)


def _dirs(conn: sqlite3.Connection) -> Build:
    """The `dirs` group: each directory (a row before the rows under it) and each file, in path order. When the room is
    short, the directories are kept first (in path order) and the files fill what is left, so no folder is hidden."""
    ids, routes = graph_store.file_ids(conn), graph_store.route_counts(conn)
    paths = _paths(conn, ids)

    def build(room: int) -> tuple[list[dict], int]:
        files_in: dict[str, int] = {}
        routes_in: dict[str, int] = {}
        for path in paths:
            parts = path.split("/")
            for depth in range(1, len(parts)):
                above = "/".join(parts[:depth]) + "/"
                files_in[above] = files_in.get(above, 0) + 1
                routes_in[above] = routes_in.get(above, 0) + routes.get(path, 0)
        entries: list[tuple[str, str, str]] = []  # (kind, path or directory, label), in path order
        seen: set[str] = set()
        for path in paths:
            parts = path.split("/")
            for depth in range(1, len(parts)):
                above = "/".join(parts[:depth]) + "/"
                if above not in seen:
                    seen.add(above)
                    entries.append(("dir", above, parts[depth - 1]))
            entries.append(("file", path, ""))
        # Past the room, every directory keeps its place before any file does (a big folder's files must never hide a
        # later folder), and the files fill what is left, in path order.
        dirs_left = min(len(seen), max(0, room))
        files_left = max(0, room) - dirs_left
        rows: list[dict] = []
        for kind, name, label in entries:
            if kind == "dir":
                if dirs_left > 0:
                    dirs_left -= 1
                    rows.append(_row(name, label, "dir", files=files_in[name], routes=routes_in[name]))
            elif files_left > 0:
                files_left -= 1
                rows.append(_file_row(name, ids[name][0], ids[name][1], routes.get(name, 0)))
        return rows, len(entries)

    return build


def _group(label: str, rows: Sequence[dict]) -> tuple[str, Build]:
    """A group whose rows are all known: cut to the room left."""

    def build(room: int) -> tuple[list[dict], int]:
        return list(rows[:room]), len(rows)

    return label, build


def _start(conn: sqlite3.Connection) -> Build:
    """`Start from code`: the `file` nodes of the repository in path order (a doc starts no flow)."""
    ids, routes = graph_store.file_ids(conn), graph_store.route_counts(conn)
    paths = [path for path in _paths(conn, ids) if ids[path][1] == "file"]

    def build(room: int) -> tuple[list[dict], int]:
        return [_file_row(path, ids[path][0], "file", routes.get(path, 0)) for path in paths[:room]], len(paths)

    return build


def _roots(conn: sqlite3.Connection) -> Build:
    found = graph_store.roots(conn, ROOTS_MAX)

    def build(room: int) -> tuple[list[dict], int]:
        return [_row(n.id, graph_walk.node_label(n), n.kind, inferred=True) for n in found[:room]], len(found)

    return build


def _looked_for(card: graph_card.Card, agg: Aggregate, label: str) -> str:
    """The text of an entry-point-less repository, or `""` when it has an entry point."""
    if card.entry_points:
        return ""
    names = [name for name, _ in agg.langs[:LOOKED_LANGS]]
    readers = list(dict.fromkeys(LOOKED_FOR[name] for name in names if name in LOOKED_FOR))
    return (f"No entry points found in {clean(label)} ({', '.join(names) if names else NO_SOURCE}). "
            f"Looked for: {', '.join(readers) if readers else NO_READER}.")


def _owner(conn: sqlite3.Connection, owner: graph_card.Owner) -> Build:
    def build(room: int) -> tuple[list[dict], int]:
        rows = []
        for entry in owner.rows[:room]:
            found = _node(conn, entry.id)
            if found is not None:
                rows.append(_row(entry.id, graph_walk.node_label(found), "route", key=entry.key,
                                 tests=min(entry.tests, graph_walk.TESTS_MAX)))
        return rows, len(owner.rows)

    return build


def _targets(conn: sqlite3.Connection) -> list[tuple[str, Build]]:
    """`Entities`, `Interfaces` and `Methods`: the symbols that are the target of the edges of each group's kinds, by
    in-degree (distinct sources, descending), then label, then id. A symbol is in the first group it qualifies for; an
    interface is not one when a member it contains is handled by a route."""
    taken: set[str] = set()
    groups: list[tuple[str, Build]] = []
    for label, kinds in TARGET_GROUPS:
        marks = ", ".join("?" * len(kinds))
        found = conn.execute(f"SELECT dst, COUNT(DISTINCT src) AS n FROM edges WHERE kind IN ({marks}) GROUP BY dst "
                             "ORDER BY n DESC, dst LIMIT ?", (*kinds, TARGETS_READ_MAX)).fetchall()
        ranked: list[tuple[int, str, str]] = []
        for dst, degree in found:
            if type(dst) is not str or type(degree) is not int or dst in taken:
                continue
            symbol = _node(conn, dst)
            if symbol is None or symbol.kind != "symbol":
                continue
            if label == "Interfaces" and conn.execute(
                    "SELECT 1 FROM edges c WHERE c.src = ? AND c.kind = 'contains' AND EXISTS "
                    "(SELECT 1 FROM edges h WHERE h.dst = c.dst AND h.kind = 'handled_by') LIMIT 1", (dst,)).fetchone():
                continue
            taken.add(dst)
            ranked.append((degree, graph_walk.node_label(symbol), symbol.id))
        ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
        rows = [_row(ident, name, "symbol") for _, name, ident in ranked]
        groups.append(_group(label, rows))
    return groups


def _entities(conn: sqlite3.Connection) -> list[tuple[str, Build]]:
    """`Entities`, `Tables` and `Client state` (K9e §8): the entity symbols (named `<Class> (<table>)` when a table joins
    them, the domain view's label), the tables no entity joins and the client stores, each by label then id."""
    ents = graph_walk.entities(conn)
    tables_of: dict[str, list[str]] = {}
    for table_id, symbol_id in ents.joined.items():
        tables_of.setdefault(symbol_id, []).append(ents.tables[table_id].name.removeprefix("table:"))
    made: list[list[tuple[str, str, dict]]] = [[], [], []]
    for ident, symbol in ents.symbols.items():
        names = sorted(tables_of.get(ident, ()))
        label = f"{symbol.name} ({', '.join(names)})" if names else graph_walk.node_label(symbol)
        made[0].append((clean(label), ident, _row(ident, label, "symbol")))
    for ident, found in ents.tables.items():
        if ident not in ents.joined:
            made[1].append((clean(found.name.removeprefix("table:")), ident,
                            _row(ident, found.name.removeprefix("table:"), "table", key=found.name)))
    for ident, found in ents.states.items():
        made[2].append((clean(found.name), ident, _row(ident, found.name, "state")))
    return [_group(label, [row for *_, row in sorted(rows, key=lambda item: item[:2])])
            for label, rows in zip(ENTITY_GROUPS, made, strict=True)]


def _repos(stores: Mapping[str, sqlite3.Connection], members: Sequence[Member]) -> list[tuple[str, Build]]:
    """`pack` then `git only`, each by label then id; a member with no store has zero counts and no date."""
    made: dict[bool, list[tuple[str, str, dict]]] = {True: [], False: []}
    for member in members:
        agg = aggregate(stores[member.id]) if member.id in stores else EMPTY
        row = _row(member.id, member.label, "repo", files=agg.files, routes=agg.routes,
                   indexed_on="" if agg == EMPTY else agg.indexed_on)
        row.update(language=agg.language, has_pack=member.has_pack, cluster="")
        made[member.has_pack].append((row["label"], member.id, row))
    return [_group(label, [row for *_, row in sorted(made[has_pack], key=lambda item: item[:2])])
            for label, has_pack in ((PACK, True), (GIT_ONLY, False))]


def choices(name: str, stores: Mapping[str, sqlite3.Connection], links: graph_links.LinkSet | None,
            members: Sequence[Member], *, serving: str = "") -> dict:
    """The body of `GET /api/graph/choices?list=<name>` (K9v §5).

    For `repos`, `stores` maps a member id to its open store (no entry for a member whose store failed) and the counts
    are read here with `aggregate`, so the caller has bounded each connection first. For the other lists it holds
    exactly `{serving: conn}`; with no store the list is empty. `links` is part of the contract and is not read in
    K9v. Rows of all groups together are cut at `ROWS_MAX`, in order, a group left with no rows is dropped, and `more`
    counts the rows past the cut. `looked_for` is set only for an `entries` list of a repository with no entry point."""
    if name not in LISTS:
        raise ValueError("unknown list")
    conn = stores.get(serving)
    looked_for = ""
    skipped = 0  # rows an owner group could not hold: they count as past the cut
    if name == "repos":
        groups = _repos(stores, members)
    elif conn is None:
        groups = []
    elif name == "dirs":
        groups = [(DIRECTORIES, _dirs(conn))]
    elif name == "targets":
        groups = _targets(conn)
    elif name == "entities":
        groups = _entities(conn)
    else:
        card = graph_card.card(conn, "")
        groups = [(clean(owner.owner), _owner(conn, owner)) for owner in card.entry_points]
        groups += [(ROOTS, _roots(conn)), (START, _start(conn))]
        skipped = sum(owner.more for owner in card.entry_points)
        home = next((m.label for m in members if m.id == serving), "this repository")
        looked_for = _looked_for(card, aggregate(conn), home)
    room, total, out = ROWS_MAX, 0, []
    for label, build in groups:
        rows, count = build(room)
        total += count
        room -= len(rows)
        if rows:
            out.append({"label": label, "rows": rows})
    return {"list": name, "groups": out, "more": total - (ROWS_MAX - room) + skipped, "looked_for": looked_for}
