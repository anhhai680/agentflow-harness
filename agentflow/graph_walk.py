"""The walks behind `agentflow graph diagram` (K6, docs/agentflow-agentflow-knowledge-graph-k6-proposal.md §1).

This module holds the data types a walk returns and a diagram is built from. A walk reads the graph through
`graph_store`'s existing reads only and returns a `Subgraph`; `graph_diagram` (pure) turns that into text and JSON.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from agentflow import graph_impact, graph_links, graph_store
from agentflow.doctor import printable
from agentflow.graph_model import Node

VIEWS = ("repos", "module", "flow", "trace")
DEPTHS = {"module": (1, 3), "flow": (4, 8)}  # view -> (default, max); repos and trace take no depth
HARD_STOP = 10  # a walk stops at HARD_STOP * max_nodes nodes (§4)
TEXT_MAX = 512  # the longest target text a lookup takes (§5)
CANDIDATES_MAX = 20  # the most node ids an `Ambiguous` names
MISSING_CUT = 80  # the characters of a target a `Missing` message quotes
TAKES = {"module": ("file", "doc", "package"), "flow": ("route", "symbol", "file"), "trace": ("item", "doc")}  # §5
FILE_KINDS = ("file", "doc")


@dataclass(frozen=True)
class Indexed:
    repo: str  # "" for this repository; a sibling's or a workspace member's graph_impact.label
    commit: str  # the first 8 characters of the indexed commit (checked; else "")
    indexed_on: str  # "YYYY-MM-DD" or "date unknown"


@dataclass(frozen=True)
class DNode:
    key: str  # unique in a Subgraph: the store's node id; "repo:<member id>"; "link:<provider id>:<path>:<key>"
    kind: str  # a NODE_KINDS value, "repo" or "link" ("more" is added by graph_diagram only)
    label: str  # already cleaned (§3); graph_diagram cleans it again, which changes nothing
    layer: int = 0  # the walk's distance from a root (trace: its fixed layer), used by the cap and the layout
    group: str = ""  # module view: the module's subgraph label for a node inside it, else ""
    current: bool = False  # run-page trace only (§8): the run's own `run` node and the `pr` nodes it contains


@dataclass(frozen=True)
class DEdge:
    src: str  # DNode.key
    dst: str  # DNode.key
    kind: str  # an EDGE_KINDS value, or "link" in repos and flow
    label: str  # "" or engine text such as "imports", "package x3"
    heuristic: bool  # drawn dashed


@dataclass(frozen=True)
class Subgraph:
    view: str  # a VIEWS value
    nodes: tuple[DNode, ...]  # every node the walk reached, in no particular order
    edges: tuple[DEdge, ...]  # both ends in `nodes`
    indexed: tuple[Indexed, ...]  # the indexes the walk read, sorted by repo label
    stopped: bool  # the walk hit its hard stop, so the cut count is a floor ("and N+ more")


@dataclass(frozen=True)
class Target:
    node: Node | None  # the resolved node, or None for a module directory prefix
    prefix: str = ""  # module view only: "<dir>/" when the target is a directory


@dataclass(frozen=True)
class Missing:
    message: str  # "no such target in the index: <target>", or a kind refusal (§5)


@dataclass(frozen=True)
class Ambiguous:
    candidates: tuple[str, ...]  # up to 20 node ids, sorted


# --- resolving a target (§5) ---


def _missing(text: str) -> Missing:
    return Missing(f"no such target in the index: {printable(text)[:MISSING_CUT]}")


def _found(conn: sqlite3.Connection, view: str, text: str) -> list[Node] | Target | None:
    """The nodes the first step that finds something gives (§5), or the directory prefix, or None. Reads the index
    through `graph_store` only: the text is a key to look up, never a path to open."""
    if ":" in text:
        node = graph_store.node(conn, text)
        if node is not None:
            return [node]
    if text.startswith(("http:", "grpc:")):
        hits = graph_store.search(conn, text, kind="route", limit=graph_store.SEARCH_MAX)
        routes = {h.node.id: h.node for h in hits if h.node.name == text and h.node.trust != "model"}
        if routes:
            return list(routes.values())
    path = text[:-1] if text.endswith("/") else text
    indexed = graph_store.files(conn)
    if path in indexed:
        nodes = [n for n in graph_store.nodes_at(conn, path) if n.kind in FILE_KINDS]
        if nodes:
            return nodes
    if view == "module" and path and any(key.startswith(path + "/") for key in indexed):
        return Target(None, path + "/")
    if view == "flow":
        hits = graph_store.search(conn, text, kind="symbol", limit=graph_store.SEARCH_MAX)
        symbols = {h.node.id: h.node for h in hits if h.node.name == text}
        return list(symbols.values()) or None
    if view == "trace":
        item = graph_store.node(conn, "item:" + text)
        return [item] if item is not None else None
    return None


def _ambiguous(ids: list[str]) -> Ambiguous:
    return Ambiguous(tuple(sorted(set(ids)))[:CANDIDATES_MAX])


def _refused(kind: str, view: str) -> Missing:
    return Missing(f"a {kind} node is not a target of the {view} view")


def resolve(conn: sqlite3.Connection, view: str, text: str) -> Target | Missing | Ambiguous:
    """What `text` names in the index, for `view` (§5): a node id, a route key, a path or directory, a symbol name or an
    item id, in that order, the first step that finds something winning. Never raises on odd text."""
    if not text or len(text) > TEXT_MAX:
        return _missing(text)
    found = _found(conn, view, text)
    if found is None:
        return _missing(text)
    if isinstance(found, Target):
        return found
    if len(found) > 1:
        return _ambiguous([n.id for n in found])
    node = found[0]
    if node.kind not in TAKES[view]:
        return _refused(node.kind, view)
    if view == "trace" and node.kind == "doc":
        items = [far for edge, far in graph_store.neighbours(conn, node.id, 1)
                 if edge.src == node.id and edge.kind == "specifies" and far.kind == "item"]
        if not items:
            return _refused(node.kind, view)
        if len(items) > 1:
            return _ambiguous([n.id for n in items])
        return Target(items[0])
    return Target(node)


# --- the walks ---


def _indexed(conn: sqlite3.Connection, label: str) -> Indexed:
    """The line of one store `conn` reads: `label`, the commit's first 8 characters when it is a hex id, and the
    date the index was built (`graph_impact.indexed_on`)."""
    meta = graph_store.meta(conn)
    commit = meta.get("commit", "")
    return Indexed(label, commit[:8] if graph_links.COMMIT.fullmatch(commit) else "",
                   graph_impact.indexed_on(meta.get("built_at")))


def _label(node: Node) -> str:
    from agentflow.graph_diagram import clean  # graph_diagram imports this module's types

    return clean(f"{node.kind} {node.path}")


def _lifted(conn: sqlite3.Connection, node: Node) -> Node | None:
    """The file that holds `node` (a symbol or a route): its `contains` parent when that is a file, else None."""
    if node.kind in FILE_KINDS:
        return node
    for src in graph_store.incoming(conn, node.id, ["contains"]):
        parent = graph_store.node(conn, src)
        if parent is not None and parent.kind in FILE_KINDS:
            return parent
    return None


def _links_of(conn: sqlite3.Connection, here: Node) -> tuple[list[tuple[Node, DEdge]], list[tuple[Node, Node]]]:
    """One file's neighbours for the module view: each file it imports or that imports or tests it, with the edge
    between them, and the symbol references of the file lifted to files as `(source file, target file)` pairs."""
    near = graph_store.neighbours(conn, here.id, 1)
    linked: list[tuple[Node, DEdge]] = []
    for edge, far in near:
        if far.kind in FILE_KINDS and edge.kind == "imports" and edge.src == here.id:
            linked.append((far, DEdge(here.id, far.id, "imports", "imports", edge.confidence == "heuristic")))
    rows = {(e.src, e.kind): e.confidence == "heuristic" for e, _ in near if e.dst == here.id}
    for src in graph_store.incoming(conn, here.id, ["imports", "tests"]):
        far = graph_store.node(conn, src)
        if far is None or far.kind not in FILE_KINDS:
            continue
        kinds = [k for k in ("imports", "tests") if (src, k) in rows] or ["imports"]  # a row the cap cut: `imports`
        for kind in kinds:
            linked.append((far, DEdge(src, here.id, kind, kind, rows.get((src, kind), False))))
    refs: list[tuple[Node, Node]] = []
    for edge, symbol in near:
        if edge.kind != "contains" or edge.src != here.id or symbol.kind != "symbol":
            continue
        for ref, other in graph_store.neighbours(conn, symbol.id, 1):
            if ref.kind != "references":
                continue
            there = _lifted(conn, other)
            if there is None or there.id == here.id:
                continue
            refs.append((here, there) if ref.src == symbol.id else (there, here))
    return linked, refs


def _roots(conn: sqlite3.Connection, root: Target, limit: int) -> tuple[list[Node], str, bool]:
    """The module's files (sorted by path), the module's name, and whether `limit` cut the list."""
    if root.node is not None and root.node.kind in FILE_KINDS:
        return [root.node], root.node.path, False
    prefix = root.prefix if root.node is None else root.node.path.rpartition("/")[0]
    prefix = prefix if prefix.endswith("/") or not prefix else prefix + "/"
    nodes: list[Node] = []
    for path in sorted(key for key in graph_store.files(conn) if key.startswith(prefix)):
        found = [n for n in graph_store.nodes_at(conn, path) if n.kind in FILE_KINDS]
        if found:
            if len(nodes) >= limit:
                return nodes, prefix.rstrip("/") or ".", True
            nodes.append(found[0])
    return nodes, prefix.rstrip("/") or ".", False


def module(conn: sqlite3.Connection, root: Target, depth: int, max_nodes: int) -> Subgraph:
    """The module view (§2): the module's files, then by layer the files they import and the files that import or
    test them, up to `depth`, with symbol references collapsed to file level. Stops at `HARD_STOP * max_nodes`."""
    limit = HARD_STOP * max_nodes
    files, name, stopped = _roots(conn, root, limit)
    group = _group(name)
    nodes: dict[str, DNode] = {n.id: DNode(n.id, n.kind, _label(n), 0, group) for n in files}
    frontier = list(files)
    edges: dict[tuple[str, str, str], DEdge] = {}
    refs: set[tuple[str, str]] = set()
    for layer in range(1, depth + 1):
        found: list[Node] = []
        for here in frontier:
            linked, lifted = _links_of(conn, here)
            for far, edge in linked:
                edges.setdefault((edge.src, edge.dst, edge.kind), edge)
                if far.id not in nodes and all(far.id != f.id for f in found):
                    found.append(far)
            refs.update((a.id, b.id) for a, b in lifted)
        frontier = []
        for far in sorted(found, key=lambda n: n.id):
            if len(nodes) >= limit:
                stopped = True
                break
            nodes[far.id] = DNode(far.id, far.kind, _label(far), layer)
            frontier.append(far)
    for src, dst in sorted(refs):
        edges.setdefault((src, dst, "references"), DEdge(src, dst, "references", "references", True))
    kept = tuple(e for k, e in sorted(edges.items()) if e.src in nodes and e.dst in nodes and e.src != e.dst)
    return Subgraph("module", tuple(nodes.values()), kept, (_indexed(conn, ""),), stopped)


def _group(name: str) -> str:
    from agentflow.graph_diagram import clean

    return clean(f"module {name}")
