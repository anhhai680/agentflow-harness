"""The repository card (K9b §8): what a repository serves, stores, depends on and tests, read from its index.

`card` reads the store through `graph_store` and `graph_walk.handlers`/`owner` only. It is deterministic (everything is
sorted) and reads no clock: the only date is the index's own `built_at`. A node's text, a summary or a doc's prose never
reaches a `Card`; only checked names, `path:line` pointers and counts do.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from agentflow import graph_impact, graph_links, graph_store, graph_walk
from agentflow.context_pack import SAFE_ID
from agentflow.graph_diagram import clean
from agentflow.graph_model import Node
from agentflow.graph_report import sha12

CARD_OWNERS, CARD_ROWS, CARD_ENTITIES, CARD_PACKAGES = 40, 25, 50, 50
CARD_DOCS = 3  # docs pointers per entity
FAMILIES = ("http", "grpc", "screen", "msg", "gw", "cmd", "job")  # the key families, in the card's order; a route key's text
# before its first ":". A route of no family here is not an entry point.
PACKAGES_READ_MAX = 10_000  # the `depends_on` targets read to sort the names (the cut is taken after sorting)
PATH_MAX = 200


@dataclass(frozen=True)
class Handler:
    id: str  # store node id
    label: str  # graph_diagram.clean
    path: str
    line: int
    heuristic: bool  # a heuristic `handled_by` edge or the walk-time handler (§3)


@dataclass(frozen=True)
class Row:  # one entry point: a route node
    id: str
    key: str  # the checked route key
    path: str
    line: int
    tests: int  # distinct `tests` sources whose target is the handler's file (the route's own file with no handler)
    handler: Handler | None  # the first of graph_walk.handlers(); None when there is none


@dataclass(frozen=True)
class Owner:
    kind: str  # a FAMILIES value
    owner: str  # cleaned label of graph_walk.owner(handler), else the route's file path
    path: str  # the owner's file (the route's file for a file owner)
    rows: tuple[Row, ...]  # by key, then id; at most CARD_ROWS
    more: int  # rows past CARD_ROWS


@dataclass(frozen=True)
class Entity:
    id: str
    label: str  # graph_diagram.clean
    path: str
    line: int
    docs: tuple[str, ...]  # "path:line" of `specs`, then `docs`, from graph_store.why; SAFE_ID; at most CARD_DOCS


@dataclass(frozen=True)
class Card:
    repo: str  # the label passed in
    commit: str  # the store's commit, 12 hex, else ""
    indexed_on: str  # graph_impact.indexed_on(meta built_at)
    counts: Mapping[str, int]  # route nodes per FAMILIES value that has any, all of them (never cut)
    entry_points: tuple[Owner, ...]  # by FAMILIES order, then owner, then path; at most CARD_OWNERS
    owners_more: int
    entities: tuple[Entity, ...]  # distinct `stores` targets, by id; at most CARD_ENTITIES
    entities_more: int
    packages: tuple[str, ...]  # distinct `depends_on` target names passing SAFE_ID, sorted; at most CARD_PACKAGES
    packages_more: int
    tests: int  # distinct `tests` sources


def _node(conn: sqlite3.Connection, node_id: str) -> Node | None:
    try:
        found = graph_store.node(conn, node_id)
    except (graph_store.Unusable, sqlite3.Error):
        return None
    return found if found is not None and found.trust != "model" else None


class _Files:
    """The `file` node id of a path, and how many tests reach it, each looked up once."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.ids: dict[str, str] = {}
        self.tests: dict[str, int] = {}

    def file_id(self, path: str) -> str:
        if path not in self.ids:
            try:
                self.ids[path] = next((n.id for n in graph_store.nodes_at(self.conn, path) if n.kind == "file"), "")
            except (graph_store.Unusable, sqlite3.Error):
                self.ids[path] = ""
        return self.ids[path]

    def tests_at(self, path: str) -> int:
        if path not in self.tests:
            file_id = self.file_id(path)
            try:
                self.tests[path] = len(graph_store.incoming(self.conn, file_id, ["tests"])) if file_id else 0
            except sqlite3.Error:
                self.tests[path] = 0
        return self.tests[path]


def _family(route: Node) -> str:
    """The key family of a route node, or "" when its name fails `SAFE_ID` or has none of `FAMILIES`."""
    family = route.name.partition(":")[0]
    return family if SAFE_ID.fullmatch(route.name) is not None and family in FAMILIES else ""


def _entry_points(conn: sqlite3.Connection) -> tuple[dict[str, int], tuple[Owner, ...], int]:
    try:
        routes = graph_store.nodes_of(conn, "route", cap=graph_walk.ROUTES_MAX)
    except sqlite3.Error:
        routes = []
    files = _Files(conn)
    counts = dict.fromkeys(FAMILIES, 0)
    groups: dict[tuple[str, str, str], list[Row]] = {}
    for found in routes:
        family = _family(found)
        if not family:
            continue
        counts[family] += 1
        try:
            handlers = graph_walk.handlers(conn, found)
        except (graph_store.Unusable, sqlite3.Error):
            handlers = ()
        handler = handlers[0] if handlers else None
        home = owner_node = None
        if handler is not None:
            home = Handler(handler[0].id, clean(handler[0].name), handler[0].path, handler[0].line, handler[1])
            try:
                owner_node = graph_walk.owner(conn, handler[0])
            except (graph_store.Unusable, sqlite3.Error):
                owner_node = None
        label, path = (clean(owner_node.name), owner_node.path) if owner_node else (clean(found.path, PATH_MAX), found.path)
        row = Row(found.id, found.name, found.path, found.line, files.tests_at(handler[0].path if handler else found.path), home)
        groups.setdefault((family, label, path), []).append(row)
    owners = []
    for (family, label, path), rows in sorted(groups.items(), key=lambda kv: (FAMILIES.index(kv[0][0]), kv[0][1], kv[0][2])):
        rows.sort(key=lambda r: (r.key, r.id))
        owners.append(Owner(family, label, path, tuple(rows[:CARD_ROWS]), max(len(rows) - CARD_ROWS, 0)))
    return {k: n for k, n in counts.items() if n}, tuple(owners[:CARD_OWNERS]), max(len(owners) - CARD_OWNERS, 0)


def _docs(conn: sqlite3.Connection, entity: Node, files: _Files) -> tuple[str, ...]:
    file_id = files.file_id(entity.path)
    try:
        groups = graph_store.why(conn, [entity.id, file_id] if file_id else [entity.id])
    except (graph_store.Unusable, sqlite3.Error):
        return ()
    found: list[str] = []
    for group in ("specs", "docs"):
        for row in groups.get(group, ([], 0))[0]:
            pointer = f"{row.path}:{row.line}"
            if SAFE_ID.fullmatch(pointer) is not None and pointer not in found:
                found.append(pointer)
    return tuple(found[:CARD_DOCS])


def _entities(conn: sqlite3.Connection) -> tuple[tuple[Entity, ...], int]:
    try:
        ids, total = graph_store.distinct_ends(conn, "stores", "dst", CARD_ENTITIES)
    except sqlite3.Error:
        return (), 0
    files = _Files(conn)
    out = []
    for node_id in ids:
        found = _node(conn, node_id)
        if found is not None and found.kind == "symbol":
            out.append(Entity(found.id, clean(found.name), found.path, found.line, _docs(conn, found, files)))
    return tuple(out), max(total - len(ids), 0)


def _packages(conn: sqlite3.Connection) -> tuple[tuple[str, ...], int]:
    try:
        ids, total = graph_store.distinct_ends(conn, "depends_on", "dst", PACKAGES_READ_MAX)
    except sqlite3.Error:
        return (), 0
    names = set()
    for node_id in ids:
        found = _node(conn, node_id)
        if found is not None and SAFE_ID.fullmatch(found.name) is not None:
            names.add(found.name)
    ordered = sorted(names)
    return tuple(ordered[:CARD_PACKAGES]), max(len(ordered) - CARD_PACKAGES, 0) + max(total - len(ids), 0)


def card(conn: sqlite3.Connection, label: str) -> Card:
    """The card of the index `conn` reads, `label` being the repository's name (§8). Never raises for what the store
    holds: a row that cannot be read is skipped."""
    try:
        meta = graph_store.meta(conn)
    except sqlite3.Error:
        meta = {}
    commit = meta.get("commit", "")
    counts, owners, owners_more = _entry_points(conn)
    entities, entities_more = _entities(conn)
    packages, packages_more = _packages(conn)
    try:
        tests = graph_store.distinct_ends(conn, "tests", "src", 0)[1]
    except sqlite3.Error:
        tests = 0
    return Card(label, sha12(commit) if graph_links.COMMIT.fullmatch(commit) else "", graph_impact.indexed_on(meta.get("built_at", "")),
                counts, owners, owners_more, entities, entities_more, packages, packages_more, tests)
